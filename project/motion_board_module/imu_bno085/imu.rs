use serialport::SerialPort;
use std::io::Read;
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const UART_BAUD: u32 = 3_000_000;

// Match the byte spacing used by the C++ UART driver.
const UART_TX_BYTE_GAP_US: u64 = 100;
const UART_DELIMITER: u8 = 0x7E;
const UART_ESCAPE: u8 = 0x7D;
const UART_PROTOCOL_SHTP: u8 = 0x01;

const CHANNEL_EXECUTABLE: u8 = 1;
const CHANNEL_CONTROL: u8 = 2;
const CHANNEL_NONWAKE_REPORT: u8 = 3;

const REPORT_ACCELEROMETER: u8 = 0x01;
const REPORT_GYROSCOPE_CALIBRATED: u8 = 0x02;
const REPORT_ROTATION_VECTOR: u8 = 0x05;

const SCALE_Q8: f32 = 1.0 / 256.0;
const SCALE_Q9: f32 = 1.0 / 512.0;
const SCALE_Q14: f32 = 1.0 / 16_384.0;

const MAX_UART_FRAME: usize = 512;

#[derive(Debug, Default, Clone, Copy)]
pub struct ImuSnapshot {
    pub rpy: [f32; 3],
    pub acc: [f32; 3],
    pub gyro: [f32; 3],
    pub last_update_ns: u64,
    /// Per-component arrival time. A gyro report does not refresh ACC/RPY.
    pub component_updates: [Option<Instant>; 3],
    pub ok: bool,
}

fn unix_time_ns() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_nanos().min(u64::MAX as u128) as u64)
        .unwrap_or(0)
}

fn read_i16_le(data: &[u8], offset: usize) -> Option<i16> {
    let bytes: [u8; 2] = data.get(offset..offset + 2)?.try_into().ok()?;
    Some(i16::from_le_bytes(bytes))
}

fn read_u32_le(data: &[u8], offset: usize) -> Option<u32> {
    let bytes: [u8; 4] = data.get(offset..offset + 4)?.try_into().ok()?;
    Some(u32::from_le_bytes(bytes))
}

fn env_flag(name: &str) -> bool {
    std::env::var(name)
        .map(|value| {
            matches!(
                value.trim().to_ascii_lowercase().as_str(),
                "1" | "true" | "yes" | "on"
            )
        })
        .unwrap_or(false)
}

/// Convert the BNO085 Rotation Vector [i, j, k, real] to [roll, pitch, yaw].
/// The returned angles are radians.
fn quaternion_to_rpy(q: [f32; 4]) -> [f32; 3] {
    let (x, y, z, w) = (q[0], q[1], q[2], q[3]);

    let roll = (2.0 * (w * x + y * z))
        .atan2(1.0 - 2.0 * (x * x + y * y));
    let pitch = (2.0 * (w * y - z * x))
        .clamp(-1.0, 1.0)
        .asin();
    let yaw = (2.0 * (w * z + x * y))
        .atan2(1.0 - 2.0 * (y * y + z * z));

    [roll, pitch, yaw]
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ImuState {
    Resetting,
    Idle,
}

struct ImuDebugStats {
    enabled: bool,
    last_log: Instant,
    bytes_read: u64,
    shtp_packets: u64,
    recognized_reports: u64,
    short_reports: u64,
    unknown_reports: u64,
    invalid_frames: u64,
    last_ids: Vec<(u8, usize)>,
}

impl ImuDebugStats {
    fn new(enabled: bool) -> Self {
        Self {
            enabled,
            last_log: Instant::now(),
            bytes_read: 0,
            shtp_packets: 0,
            recognized_reports: 0,
            short_reports: 0,
            unknown_reports: 0,
            invalid_frames: 0,
            last_ids: Vec::new(),
        }
    }

    fn note_id(&mut self, id: u8, len: usize) {
        if self.enabled && self.last_ids.len() < 16 {
            self.last_ids.push((id, len));
        }
    }

    fn maybe_log(&mut self, snapshot: &ImuSnapshot) {
        if !self.enabled || self.last_log.elapsed() < Duration::from_secs(2) {
            return;
        }

        eprintln!(
            "[IMU] bytes={} shtp_packets={} parsed_reports={} short_reports={} unknown_reports={} invalid_frames={} ok={} rpy={:?} acc={:?} gyro={:?} component_updates={:?} report_ids={:?}",
            self.bytes_read,
            self.shtp_packets,
            self.recognized_reports,
            self.short_reports,
            self.unknown_reports,
            self.invalid_frames,
            snapshot.ok,
            snapshot.rpy,
            snapshot.acc,
            snapshot.gyro,
            snapshot.component_updates,
            self.last_ids
        );

        self.last_log = Instant::now();
        self.bytes_read = 0;
        self.shtp_packets = 0;
        self.recognized_reports = 0;
        self.short_reports = 0;
        self.unknown_reports = 0;
        self.invalid_frames = 0;
        self.last_ids.clear();
    }
}

struct Bno085Parser {
    // UART frame contents after the opening delimiter:
    // protocol ID followed by the unescaped SHTP packet.
    frame: Vec<u8>,
    in_frame: bool,
    escaped: bool,
    tx_sequence: [u8; 6],
    state: ImuState,
    host_timestamp_ns: u64,
    base_timestamp_ns: Option<i128>,
    sample_timestamp_ns: Option<i128>,
    feature_period_us: [Option<u32>; 256],
}

impl Bno085Parser {
    fn new() -> Self {
        Self {
            frame: Vec::with_capacity(128),
            in_frame: false,
            escaped: false,
            tx_sequence: [0; 6],
            state: ImuState::Resetting,
            host_timestamp_ns: 0,
            base_timestamp_ns: None,
            sample_timestamp_ns: None,
            feature_period_us: [None; 256],
        }
    }

    fn make_uart_frame(&mut self, channel: u8, payload: &[u8]) -> Vec<u8> {
        let packet_len = payload.len() + 4;
        let mut packet = Vec::with_capacity(packet_len);
        packet.extend_from_slice(&(packet_len as u16).to_le_bytes());
        packet.push(channel);

        let seq_index = channel as usize;
        let sequence = self.tx_sequence.get(seq_index).copied().unwrap_or(0);
        if let Some(counter) = self.tx_sequence.get_mut(seq_index) {
            *counter = counter.wrapping_add(1);
        }
        packet.push(sequence);
        packet.extend_from_slice(payload);

        let mut frame = Vec::with_capacity(packet.len() + 4);
        frame.push(UART_DELIMITER);
        frame.push(UART_PROTOCOL_SHTP);
        for byte in packet {
            if byte == UART_DELIMITER || byte == UART_ESCAPE {
                frame.push(UART_ESCAPE);
                frame.push(byte ^ 0x20);
            } else {
                frame.push(byte);
            }
        }
        frame.push(UART_DELIMITER);
        frame
    }

    fn send_packet(
        &mut self,
        port: &mut dyn SerialPort,
        channel: u8,
        payload: &[u8],
    ) -> std::io::Result<()> {
        let frame = self.make_uart_frame(channel, payload);

        // Match imu_bno085.cpp: transmit one byte at a time with a 100 us gap.
        // The BNO085 SHTP-over-UART interface may not accept a burst write
        // immediately after power-up or reset.
        for byte in frame {
            port.write_all(&[byte])?;
            thread::sleep(Duration::from_micros(UART_TX_BYTE_GAP_US));
        }

        port.flush()
    }

    fn soft_reset(&mut self, port: &mut dyn SerialPort) -> std::io::Result<()> {
        // SH-2 executable channel reset request.
        self.send_packet(port, CHANNEL_EXECUTABLE, &[0x01])
    }

    fn enable_feature(
        &mut self,
        port: &mut dyn SerialPort,
        report_id: u8,
        frequency_hz: u32,
    ) -> std::io::Result<()> {
        if frequency_hz == 0 {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidInput,
                "IMU frequency must be greater than zero",
            ));
        }

        // Set Feature Command (0xFD), payload length 17.
        // report interval is in microseconds, little-endian at bytes 5..8.
        let interval_us = 1_000_000u32 / frequency_hz;
        let mut payload = [0u8; 17];
        payload[0] = 0xFD;
        payload[1] = report_id;
        payload[5..9].copy_from_slice(&interval_us.to_le_bytes());

        self.send_packet(port, CHANNEL_CONTROL, &payload)
    }

    fn configure(&mut self, port: &mut dyn SerialPort) -> std::io::Result<()> {
        self.enable_feature(port, REPORT_ACCELEROMETER, 100)?;
        thread::sleep(Duration::from_millis(2));
        self.enable_feature(port, REPORT_GYROSCOPE_CALIBRATED, 100)?;
        thread::sleep(Duration::from_millis(2));
        self.enable_feature(port, REPORT_ROTATION_VECTOR, 100)?;

        eprintln!("[IMU] Enable Acc / calibrated Gyro / Rotation Vector at 100 Hz");
        Ok(())
    }

    /// Feed arbitrary UART chunks. Handles split frames, escaped bytes,
    /// and multiple complete SHTP packets in one read.
    fn feed(
        &mut self,
        input: &[u8],
        snapshot: &mut ImuSnapshot,
        debug: &mut ImuDebugStats,
    ) -> bool {
        debug.bytes_read += input.len() as u64;
        self.host_timestamp_ns = monotonic_ns();

        let mut reset_complete = false;

        for &byte in input {
            if byte == UART_DELIMITER {
                if self.in_frame && !self.frame.is_empty() {
                    if self.process_uart_frame(snapshot, debug) {
                        reset_complete = true;
                    }
                }
                self.frame.clear();
                self.in_frame = true;
                self.escaped = false;
                continue;
            }

            if !self.in_frame {
                continue;
            }

            if self.escaped {
                self.frame.push(byte ^ 0x20);
                self.escaped = false;
            } else if byte == UART_ESCAPE {
                self.escaped = true;
            } else {
                self.frame.push(byte);
            }

            if self.frame.len() > MAX_UART_FRAME {
                debug.invalid_frames += 1;
                self.frame.clear();
                self.in_frame = false;
                self.escaped = false;
            }
        }

        reset_complete
    }

    fn process_uart_frame(
        &mut self,
        snapshot: &mut ImuSnapshot,
        debug: &mut ImuDebugStats,
    ) -> bool {
        if self.frame.len() < 5 || self.frame[0] != UART_PROTOCOL_SHTP {
            debug.invalid_frames += 1;
            return false;
        }

        // Own the packet bytes so the parser can mutate its timestamp/state.
        let packet = self.frame[1..].to_vec();
        if packet.len() < 4 {
            debug.invalid_frames += 1;
            return false;
        }

        let declared_len = u16::from_le_bytes([packet[0], packet[1]]) as usize;
        if declared_len < 4 || declared_len != packet.len() {
            debug.invalid_frames += 1;
            if debug.enabled {
                eprintln!(
                    "[IMU] SHTP length mismatch: header={}, actual={}",
                    declared_len,
                    packet.len()
                );
            }
            return false;
        }

        debug.shtp_packets += 1;
        let channel = packet[2];
        let payload = &packet[4..];

        match channel {
            CHANNEL_EXECUTABLE => {
                if payload.first() == Some(&0x01) {
                    self.state = ImuState::Idle;
                    eprintln!("[IMU] Hub Reset complete");
                    return true;
                }
            }
            CHANNEL_CONTROL => self.parse_control_responses(payload, debug),
            CHANNEL_NONWAKE_REPORT => {
                self.parse_sensor_reports(payload, snapshot, debug);
            }
            _ => {
                if debug.enabled {
                    eprintln!("[IMU] ignored SHTP channel {}", channel);
                }
            }
        }

        false
    }

    fn parse_control_responses(&mut self, mut data: &[u8], debug: &ImuDebugStats) {
        while !data.is_empty() {
            let response_id = data[0];
            let response_len = match response_id {
                0xF1 | 0xF3 | 0xF8 => 16,
                0xF5 => 4,
                0xFC => 17,
                _ => {
                    if debug.enabled {
                        eprintln!("[IMU] unsupported SH-2 response 0x{:02X}", response_id);
                    }
                    break;
                }
            };

            if data.len() < response_len {
                if debug.enabled {
                    eprintln!(
                        "[IMU] truncated SH-2 response 0x{:02X}: {} < {}",
                        response_id,
                        data.len(),
                        response_len
                    );
                }
                break;
            }

            match response_id {
                0xF1 => {
                    if data.len() >= 3 && (data[2] & 0x0F) == 0x04 {
                        if self.state != ImuState::Idle {
                            eprintln!(
                                "[IMU] SH-2 Command Response indicates reset complete (status=0x{:02X})",
                                data[2]
                            );
                        }
                        self.state = ImuState::Idle;
                    }
                }
                0xFC => {
                    let report_id = data[1] as usize;
                    let report_period = read_u32_le(data, 5).unwrap_or(0);
                    let batch_period = read_u32_le(data, 9).unwrap_or(0);
                    self.feature_period_us[report_id] = Some(report_period);

                    eprintln!(
                        "[IMU] Feature response id=0x{:02X}, report={} us, batch={} us",
                        data[1], report_period, batch_period
                    );
                }
                _ => {}
            }

            data = &data[response_len..];
        }
    }

    fn parse_sensor_reports(
        &mut self,
        mut data: &[u8],
        snapshot: &mut ImuSnapshot,
        debug: &mut ImuDebugStats,
    ) {
        while !data.is_empty() {
            let report_id = data[0];
            let report_len = match report_id {
                REPORT_ACCELEROMETER | REPORT_GYROSCOPE_CALIBRATED => 10,
                REPORT_ROTATION_VECTOR => 14,
                0xFB | 0xFA => 5,
                _ => {
                    debug.unknown_reports += 1;
                    debug.note_id(report_id, data.len());
                    if debug.enabled {
                        eprintln!("[IMU] unsupported sensor report 0x{:02X}", report_id);
                    }
                    return;
                }
            };

            if data.len() < report_len {
                debug.short_reports += 1;
                if debug.enabled {
                    eprintln!(
                        "[IMU] short report 0x{:02X}: {} < {}",
                        report_id,
                        data.len(),
                        report_len
                    );
                }
                return;
            }

            debug.note_id(report_id, report_len);

            match report_id {
                0xFB => {
                    if let Some(delta) = read_u32_le(data, 1) {
                        self.base_timestamp_ns = Some(
                            self.host_timestamp_ns as i128 - (delta as i128) * 100_000,
                        );
                    }
                }
                0xFA => {
                    if let Some(delta) = read_u32_le(data, 1) {
                        self.base_timestamp_ns = Some(
                            self.host_timestamp_ns as i128 + (delta as i128) * 100_000,
                        );
                    }
                }
                REPORT_ACCELEROMETER => {
                    if let (Some(x), Some(y), Some(z)) = (
                        read_i16_le(data, 4),
                        read_i16_le(data, 6),
                        read_i16_le(data, 8),
                    ) {
                        snapshot.acc = [
                            x as f32 * SCALE_Q8,
                            y as f32 * SCALE_Q8,
                            z as f32 * SCALE_Q8,
                        ];
                        snapshot.component_updates[0] = Some(Instant::now());
                        self.update_sample_time(data, true);
                        Self::mark_updated(snapshot, debug);
                    }
                }
                REPORT_GYROSCOPE_CALIBRATED => {
                    if let (Some(x), Some(y), Some(z)) = (
                        read_i16_le(data, 4),
                        read_i16_le(data, 6),
                        read_i16_le(data, 8),
                    ) {
                        snapshot.gyro = [
                            x as f32 * SCALE_Q9,
                            y as f32 * SCALE_Q9,
                            z as f32 * SCALE_Q9,
                        ];
                        snapshot.component_updates[1] = Some(Instant::now());
                        self.update_sample_time(data, false);
                        Self::mark_updated(snapshot, debug);
                    }
                }
                REPORT_ROTATION_VECTOR => {
                    if let (Some(i), Some(j), Some(k), Some(real)) = (
                        read_i16_le(data, 4),
                        read_i16_le(data, 6),
                        read_i16_le(data, 8),
                        read_i16_le(data, 10),
                    ) {
                        snapshot.rpy = quaternion_to_rpy([
                            i as f32 * SCALE_Q14,
                            j as f32 * SCALE_Q14,
                            k as f32 * SCALE_Q14,
                            real as f32 * SCALE_Q14,
                        ]);
                        snapshot.component_updates[2] = Some(Instant::now());
                        self.update_sample_time(data, false);
                        Self::mark_updated(snapshot, debug);
                    }
                }
                _ => {}
            }

            data = &data[report_len..];
        }
    }

    fn update_sample_time(&mut self, report: &[u8], use_base_timestamp: bool) {
        let Some(delta) = report.get(3).copied() else {
            return;
        };

        let anchor = if use_base_timestamp {
            self.base_timestamp_ns
                .unwrap_or(self.host_timestamp_ns as i128)
        } else {
            self.host_timestamp_ns as i128
        };
        self.sample_timestamp_ns = Some(anchor + (delta as i128) * 100_000);
    }

    fn mark_updated(snapshot: &mut ImuSnapshot, debug: &mut ImuDebugStats) {
        debug.recognized_reports += 1;
        snapshot.last_update_ns = unix_time_ns();
        snapshot.ok = true;
    }
}

fn monotonic_ns() -> u64 {
    // A process-relative monotonic timestamp is sufficient for correlating
    // BNO085 timestamp-reference packets inside this parser.
    use std::sync::OnceLock;
    static START: OnceLock<Instant> = OnceLock::new();
    START
        .get_or_init(Instant::now)
        .elapsed()
        .as_nanos()
        .min(u64::MAX as u128) as u64
}

/// BNO085 UART SHTP reader. Public interface intentionally matches imu.rs.
pub fn run_imu_loop(port_name: &str, tx: std::sync::mpsc::Sender<ImuSnapshot>) {
    let mut port = match serialport::new(port_name, UART_BAUD)
        .timeout(Duration::from_millis(10))
        .open()
    {
        Ok(port) => port,
        Err(error) => {
            eprintln!(
                "[IMU] cannot open {} at {} baud: {}",
                port_name, UART_BAUD, error
            );
            return;
        }
    };
    
    eprintln!("[IMU] opened {} at {} bps", port_name, UART_BAUD);

    let mut debug = ImuDebugStats::new(env_flag("G2_IMU_DEBUG"));
    if debug.enabled {
        eprintln!("[IMU] BNO085 SHTP diagnostics enabled (2-second interval), Ver: 2.0.1");
    }

    let mut imu = Bno085Parser::new();
    let mut snapshot = ImuSnapshot::default();
    let mut read_buf = [0u8; 1024];

    // Drop stale bytes from a previous process/session before resetting the hub.
    if let Err(error) = port.clear(serialport::ClearBuffer::Input) {
        eprintln!("[IMU] UART input clear failed: {}", error);
    }

    // Match imu_bno085.cpp main(): wait briefly, then issue executable reset.
    thread::sleep(Duration::from_millis(2));
    if let Err(error) = imu.soft_reset(&mut *port) {
        eprintln!("[IMU] soft reset TX failed: {}", error);
        return;
    }
    thread::sleep(Duration::from_millis(10));

    // C++ configure() blocks until the executable-channel reset-complete report.
    let reset_deadline = Instant::now() + Duration::from_secs(5);
    let mut configured = false;
    while Instant::now() < reset_deadline && !configured {
        match port.read(&mut read_buf) {
            Ok(n) if n > 0 => {
                
                // Do not rely only on the Executable-channel reset packet.
                // SH-2 may also report reset completion in a Channel 2
                // Command Response (0xF1, status low nibble == 0x04).
                // C++ configure() checks the shared state, so Rust must do
                // the same after processing every received chunk.
                let _ = imu.feed(&read_buf[..n], &mut snapshot, &mut debug);

                if imu.state == ImuState::Idle && !configured {
                    eprintln!("[IMU] SH-2 initialized; configuring sensor reports");
                    if let Err(error) = imu.configure(&mut *port) {
                        eprintln!("[IMU] feature configuration TX failed: {}", error);
                        return;
                    }
                    configured = true;
                }
            }
            Err(ref error) if error.kind() == std::io::ErrorKind::TimedOut => {}
            Err(error) => {
                eprintln!("[IMU] UART read error during reset: {}", error);
                thread::sleep(Duration::from_millis(2));
            }
            _ => {}
        }
    }

    // let reset_deadline = Instant::now() + Duration::from_secs(5);
    // let mut configured = false;

    // // RX diagnostic counters
    // let mut rx_bytes: u64 = 0;
    // let mut rx_packets: u64 = 0;
    // let mut rx_timeouts: u64 = 0;
    // let mut rx_zero: u64 = 0;
    // let mut rx_errors: u64 = 0;

    // let mut rx_diag_time = Instant::now();

    // while Instant::now() < reset_deadline && !configured {
    //     match port.read(&mut read_buf) {
    //         Ok(n) => {
    //             if n > 0 {
    //                 rx_bytes += n as u64;
    //                 rx_packets += 1;

    //                 // Print raw UART data BEFORE parser processing.
    //                 eprintln!(
    //                     "[IMU][RX RAW] {}",
    //                     read_buf[..n]
    //                         .iter()
    //                         .map(|b| format!("{:02X}", b))
    //                         .collect::<Vec<_>>()
    //                         .join(" ")
    //                 );

    //                 let _ = imu.feed(
    //                     &read_buf[..n],
    //                     &mut snapshot,
    //                     &mut debug,
    //                 );

    //                 if imu.state == ImuState::Idle && !configured {
    //                     eprintln!(
    //                         "[IMU] SH-2 initialized; configuring sensor reports"
    //                     );

    //                     if let Err(error) = imu.configure(&mut *port) {
    //                         eprintln!(
    //                             "[IMU] feature configuration TX failed: {}",
    //                             error
    //                         );
    //                         return;
    //                     }

    //                     configured = true;
    //                 }
    //             } else {
    //                 rx_zero += 1;
    //             }
    //         }

    //         Err(ref error)
    //             if error.kind() == std::io::ErrorKind::TimedOut =>
    //         {
    //             rx_timeouts += 1;
    //         }

    //         Err(error) => {
    //             rx_errors += 1;
    //             eprintln!(
    //                 "[IMU][RX ERROR] {}",
    //                 error
    //             );
    //             thread::sleep(Duration::from_millis(2));
    //         }
    //     }

    //     // Print diagnostics every 2 seconds.
    //     if rx_diag_time.elapsed() >= Duration::from_secs(2) {
    //         eprintln!(
    //             "[IMU][RX DIAG] bytes={} reads={} timeouts={} zero_reads={} errors={} state={:?}",
    //             rx_bytes,
    //             rx_packets,
    //             rx_timeouts,
    //             rx_zero,
    //             rx_errors,
    //             imu.state
    //         );

    //         rx_bytes = 0;
    //         rx_packets = 0;
    //         rx_timeouts = 0;
    //         rx_zero = 0;
    //         rx_errors = 0;

    //         rx_diag_time = Instant::now();
    //     }
    // }

    if !configured {
        eprintln!(
            "[IMU] ERROR: no reset-complete indication (Executable reset or SH-2 F1 response) within 5 seconds; sensor features were NOT enabled"
        );
        return;
    }else{
        eprintln!(
            "[IMU] Configured"
        );
    }

    loop {
        match port.read(&mut read_buf) {
            Ok(n) if n > 0 => {
                let reports_before = debug.recognized_reports;
                imu.feed(&read_buf[..n], &mut snapshot, &mut debug);

                // Send only when this read actually contained a recognized
                // sensor report; do not repeatedly resend stale snapshots.
                if debug.recognized_reports > reports_before {
                    let _ = tx.send(snapshot);
                }
            }
            Err(ref error) if error.kind() == std::io::ErrorKind::TimedOut => {}
            Err(error) => {
                eprintln!("[IMU] UART read error: {}", error);
                thread::sleep(Duration::from_millis(2));
            }
            _ => {}
        }

        debug.maybe_log(&snapshot);
    }
}

#[cfg(test)]
mod freshness_tests {
    use super::*;

    #[test]
    fn accelerometer_report_only_refreshes_acc_timestamp() {
        let stale = Instant::now() - Duration::from_secs(1);
        let mut snapshot = ImuSnapshot {
            component_updates: [Some(stale); 3],
            ..Default::default()
        };
        let mut debug = ImuDebugStats::new(false);
        let mut parser = Bno085Parser::new();

        // Report ID, sequence, status, delay, then three Q8 values.
        let mut report = vec![REPORT_ACCELEROMETER, 0, 0, 0];
        report.extend_from_slice(&256i16.to_le_bytes());
        report.extend_from_slice(&512i16.to_le_bytes());
        report.extend_from_slice(&(-256i16).to_le_bytes());

        parser.parse_sensor_reports(&report, &mut snapshot, &mut debug);

        assert_eq!(snapshot.acc, [1.0, 2.0, -1.0]);
        assert!(snapshot.component_updates[0].unwrap() > stale);
        assert_eq!(snapshot.component_updates[1], Some(stale));
        assert_eq!(snapshot.component_updates[2], Some(stale));
    }

    #[test]
    fn gyro_report_does_not_refresh_other_components() {
        let stale = Instant::now() - Duration::from_secs(1);
        let mut snapshot = ImuSnapshot {
            component_updates: [Some(stale); 3],
            ..Default::default()
        };
        let mut debug = ImuDebugStats::new(false);
        let mut parser = Bno085Parser::new();

        let mut report = vec![REPORT_GYROSCOPE_CALIBRATED, 0, 0, 0];
        report.extend_from_slice(&512i16.to_le_bytes());
        report.extend_from_slice(&(-512i16).to_le_bytes());
        report.extend_from_slice(&1024i16.to_le_bytes());

        parser.parse_sensor_reports(&report, &mut snapshot, &mut debug);

        assert_eq!(snapshot.gyro, [1.0, -1.0, 2.0]);
        assert_eq!(snapshot.component_updates[0], Some(stale));
        assert!(snapshot.component_updates[1].unwrap() > stale);
        assert_eq!(snapshot.component_updates[2], Some(stale));
    }

    #[test]
    fn rotation_vector_is_converted_to_rpy() {
        let stale = Instant::now() - Duration::from_secs(1);
        let mut snapshot = ImuSnapshot {
            component_updates: [Some(stale); 3],
            ..Default::default()
        };
        let mut debug = ImuDebugStats::new(false);
        let mut parser = Bno085Parser::new();

        // Identity quaternion [i, j, k, real] = [0, 0, 0, 1].
        let mut report = vec![REPORT_ROTATION_VECTOR, 0, 0, 0];
        for value in [0i16, 0, 0, 16_384] {
            report.extend_from_slice(&value.to_le_bytes());
        }
        report.extend_from_slice(&0i16.to_le_bytes()); // rotation-vector accuracy field

        parser.parse_sensor_reports(&report, &mut snapshot, &mut debug);

        assert!(snapshot.rpy.iter().all(|angle| angle.abs() < 1e-6));
        assert!(snapshot.component_updates[2].unwrap() > stale);
        assert_eq!(snapshot.component_updates[0], Some(stale));
        assert_eq!(snapshot.component_updates[1], Some(stale));
    }
}
