#include <unistd.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <ctime>

enum SHTP_CHANNEL {
  SHTP_CHANNEL_CMD = 0,
  SHTP_CHANNEL_EXE,
  SHTP_CHANNEL_CTRL,
  SHTP_CHANNEL_NONWAKE_REPORT,
  SHTP_CHANNEL_WAKE_REPORT,
  SHTP_CHANNEL_GYRO
};
enum IMU_STATE {
  IMU_STATE_RESETING = 0,
  IMU_STATE_IDLE,
  IMU_STATE_ON,
  IMU_STATE_SLEEP,
};

// struct {
//   /* data */
// };

#define _UART

#define UART_SIZE 512
#define SH2_SIZE 32
#define SHTP_HEADER (0x7E)
#define UART_ID (0x00)
#define SHTP_ID (0x01)

// #define _DEBUG
class Uart {
 private:
  int fd = -1;
  uint8_t rx_buf[UART_SIZE];
  int rx_Len;
  uint8_t tx_buf[UART_SIZE];
  int tx_Len;

  //   const size_t BUF_SIZE = 64;
  int openPort();
  void closePort();

 public:
  uint8_t payload[UART_SIZE];
  int payload_Len;
  int rxConsumed;

  Uart();
  ~Uart();
  void stuffing(uint8_t** ptr, uint8_t ch);
  int stuffing(uint8_t ch);
  bool unstuffing(uint8_t** in, uint8_t* out);
  virtual int txCh(uint8_t ch);
  //   virtual int rxCh(uint8_t ch) { return 0; }
  int txBuf();
  virtual int rxBuf();
  uint8_t* txHead() { return tx_buf; }
  uint8_t* rxPtr() { return rx_buf + rxConsumed; }
  uint8_t* rxHead() { return rx_buf; }
  int rxLen() const { return rx_Len; }
  void rxLen(int len) { rx_Len = len; }
  int txLen() const { return tx_Len; }
  void txLen(int len) { tx_Len = len; }
  void rxClear();
  virtual void getTimestampNs() = 0;
};

class Shtp : public Uart {
 private:
  int16_t length;
  void shtpRxUnpack(uint8_t* pack, int size);
  uint8_t txSequence[6] = {0};

 public:
  Shtp();
  ~Shtp();
  int state;
  int send();
  int shtpTxPack(SHTP_CHANNEL channel, uint8_t* pack, int size);
  int recv();
  virtual int respUnpack(uint8_t* buf, int len) = 0;
  virtual int dataUnpack(uint8_t* buf, int len) = 0;
};

class Sh2 : public Shtp {
 private:
  uint8_t req_buf[SH2_SIZE];
  int repLen;
  uint8_t resp_buf[SH2_SIZE];
  int respLen;

  uint8_t waitRespId = 0x00;
  int send(uint8_t rep_id);

 public:
  Sh2();
  ~Sh2();
  int enableAcc(int freq);
  int enableGyro(int freq);
  int enableRotation(int freq);
  int respUnpack(uint8_t* buf, int len) override;
  int dataUnpack(uint8_t* buf, int len) override;
  virtual int getBaseTimestamp(uint8_t* buf) = 0;
  virtual int getRebaseTimestamp(uint8_t* buf) = 0;
  virtual int getAccelerometer(uint8_t* buf) = 0;
  virtual int getGyroscopeCalibrated(uint8_t* buf) = 0;
  virtual int getRotationVector(uint8_t* buf) = 0;
  //   int recv(uint8_t** buf);
};

class Bno085 : public Sh2 {
 protected:
  const float point8 = 1.0f / (1 << 8);
  const float point9 = 1.0f / (1 << 9);
  const float point14 = 1.0f / (1 << 14);
  uint64_t hostTimestamp;
  uint64_t baseTimestamp;

 private:
  //   int shtpParse(uint8_t** ptr, int* size);
  // #ifdef _UART
  //   int openPort() override;
  //   void closePort() override;
  // #endif
  inline float qntofloat(int16_t qN, float pointN);
  int getBaseTimestamp(uint8_t* buf) override;
  int getRebaseTimestamp(uint8_t* buf) override;
  int getAccelerometer(uint8_t* buf) override;
  int getGyroscopeCalibrated(uint8_t* buf) override;
  int getRotationVector(uint8_t* buf) override;
  void getTimestampNs() override;
  void quat2eular(float w, float x, float y, float z);

 public:
  float acc[3];
  float gyro[3];
  float rotation[4];

  uint64_t sampleTimestamp;

  Bno085(/* args */);
  ~Bno085();

  void softReset();
  bool isIdle() { return state == IMU_STATE_IDLE; }
  void configure();
  void recvCall();
  float getMilisecond() { return sampleTimestamp * 100e-3f; }
  //   int txCh(uint8_t ch) override;
  void dataSyncAction();
#ifndef _UART
  int rxBuf() override;
#endif
};

Uart::Uart() {
  memset(rx_buf, 0, UART_SIZE);
  memset(tx_buf, 0, UART_SIZE);
  memset(payload, 0, UART_SIZE);
  tx_Len = 3;
  payload_Len = 0;
  rxClear();
  fd = openPort();
}

Uart::~Uart() { closePort(); }

Shtp::Shtp() : Uart() {
  state = IMU_STATE_RESETING;
  length = 0;
}

Shtp::~Shtp() {}

Sh2::Sh2() {
  memset(resp_buf, 0, SH2_SIZE);
  memset(req_buf, 0, SH2_SIZE);
  repLen = 0;
  respLen = 0;
}

Sh2::~Sh2() {}

Bno085::Bno085(/* args */) : Sh2() {
  hostTimestamp = 0;
  baseTimestamp = 0;
  sampleTimestamp = 0;
  memset(acc, 0, sizeof(acc));
  memset(gyro, 0, sizeof(acc));
  memset(rotation, 0, sizeof(acc));
}

Bno085::~Bno085() {}

void Uart::stuffing(uint8_t** ptr, uint8_t ch) {
  if (ch == 0x7E || ch == 0x7D) {
    **ptr++ = 0x7D;
    **ptr++ = ch ^ 0x20;
    tx_Len += 2;
  } else {
    **ptr++ = ch;
    tx_Len++;
  }
}

int Uart::stuffing(uint8_t ch) {
  int ret = 0;
  if (ch == 0x7E || ch == 0x7D) {
    ret += txCh(0x7D);
    usleep(100);
    ret += txCh(ch ^ 0x20);
    usleep(100);
  } else {
    ret += txCh(ch);
    usleep(100);
  }
  return ret;
}

bool Uart::unstuffing(uint8_t** in, uint8_t* out) {
  if (*in < rx_buf + rx_Len) {
    if (**in == 0x7D) {
      *in += 1;
      *out = **in ^ 0x20;
    } else {
      *out = **in;
    }
    payload_Len++;
    return true;
  } else {
    return false;
  }
}

int Uart::txBuf() {
  int ret = 0;

  for (int i = 0; i < tx_Len; i++) {
    ret &= txCh(tx_buf[i]);
    usleep(100);
  }

  return ret;
}

int Uart::txCh(uint8_t ch) {
#ifdef _DEBUG
  printf("%02X ", ch);
#endif
  return ::write(fd, &ch, 1);
}

int Uart::rxBuf() {
  int size = rxLen() - rxConsumed;
  if (rxConsumed > 0) {
    // rxLen(UART_SIZE - rxConsumed);
    ::memmove(rx_buf, rxPtr(), size);
  } else if (rxConsumed == rxLen()) {
    rxClear();
  }
  rxConsumed = size;
  rx_Len = rxConsumed;
  size = UART_SIZE - (size);
  size = ::read(fd, rxPtr(), size);
  if (size > 0) rxLen(size + rxLen());
  // else if (size < 0)
  //   printf("UART ERROR rx\n");
  rxConsumed = 0;
  getTimestampNs();
  // #ifdef _DEBUG

  if (rxLen() > 0) {
    printf("RX:%d, %d\n", rx_Len, rxConsumed);
    for (int i = 0; i < rx_Len; i++) {
      printf("%02X ", rx_buf[i]);
    }
    printf("\n");
  }

  // #endif
  return 0;
}
void Uart::rxClear() {
  rx_Len = 0;
  rxConsumed = 0;
}
int Shtp::send() {
  int ret = 0;

#ifdef _DEBUG
  printf("TX:\n");
#endif
  ret = txCh(SHTP_HEADER);
  usleep(100);
  ret = txCh(SHTP_ID);
  usleep(100);
  uint8_t* ptr = txHead();
  for (int i = 0; i < txLen(); i++) {
    stuffing(ptr[i]);
  }
  // ret = txBuf();
  ret = txCh(SHTP_HEADER);
  usleep(100);
#ifdef _DEBUG
  printf("\n");
#endif
  return ret;
}

int Shtp::shtpTxPack(SHTP_CHANNEL channel, uint8_t* payload, int size) {
  int16_t pacLen = size + 4;
  uint8_t* head = txHead();
  head[0] = pacLen & 0xff;
  head[1] = pacLen >> 8;
  head[2] = channel;
  head[3] = txSequence[channel]++;
  memcpy(head + 4, payload, size);
  txLen(pacLen);
  return 0;
}

int Shtp::recv() {
  int ret = 0;
  uint8_t *start, *end;
  int size = rxLen() - rxConsumed;
  start = reinterpret_cast<uint8_t*>(memchr(rxPtr(), SHTP_HEADER, size));
  if (start == NULL) {
    if (rxLen() != 0) {
      rxClear();
#ifdef _DEBUG
      printf("UART RX Clear\n");
#endif
    }

    return 0;
  }
  end = reinterpret_cast<uint8_t*>(
      memchr(start + 1, SHTP_HEADER, size - (start - rxPtr() + 1)));
  if (end == NULL) {
#ifdef _DEBUG
    printf("UART RX Continue\n");
#endif
    // if (start) memmove(rxPtr(), start, rxLen() - rxConsumed);
    // rxConsumed = rxLen() - rxConsumed;
    return 0;
  }

  rxConsumed = end - rxHead() + 1;
  if (start + 1 == end) {
    rxConsumed--;
    printf("ERROR SHTP\n");
#ifndef _DEBUG
    printf("SHTP RX:%d\n", payload_Len);
    for (int i = 0; i < payload_Len; i++) {
      printf("%02X ", payload[i]);
    }
    printf("\n");
#endif
    return -2;
  }
  uint8_t* current = start + 2;
  payload_Len = 0;
  for (int i = 0; current < end; i++) {
    Uart::unstuffing(&current,  //
                     payload + i);
    current += 1;
  }
#ifdef _DEBUG
  printf("SHTP RX:%d\n", payload_Len);
  for (int i = 0; i < payload_Len; i++) {
    printf("%02X ", payload[i]);
  }
  printf("\n");
#endif
  if (start[1] == SHTP_ID) {  // SHTP
    shtpRxUnpack(payload, payload_Len);
    // rxLen(0);
    return 1;
  } else if (start[1] == UART_ID) {  // SHTP over UART Control
    return -1;
  } else {
    return -3;
  }
}

int Sh2::send(uint8_t rep_id) {
  int size;
  SHTP_CHANNEL channel;
  req_buf[0] = rep_id;
  switch (rep_id) {
    case 0xF2:
      size = 12;
      waitRespId = 0xf1;
      channel = SHTP_CHANNEL_CTRL;
      break;
    case 0xF4:
      size = 8;
      waitRespId = 0xf3;
      channel = SHTP_CHANNEL_CTRL;
      break;
    case 0xF6:
      size = 12;
      waitRespId = 0xf5;
      channel = SHTP_CHANNEL_CTRL;
      break;
    case 0xF7:
      size = 6;
      waitRespId = 0xf5;
      channel = SHTP_CHANNEL_CTRL;
      break;
    case 0xF9:
      size = 2;
      waitRespId = 0xf8;
      channel = SHTP_CHANNEL_WAKE_REPORT;
      break;
    case 0xFD:
      size = 17;
      waitRespId = 0x00;
      channel = SHTP_CHANNEL_CTRL;
      break;
    case 0xFE:
      size = 2;
      waitRespId = 0xfc;
      channel = SHTP_CHANNEL_CTRL;
      break;
    default:
      return 1;
      break;
  }
  shtpTxPack(channel, req_buf, size);
  return Shtp::send();
}

int Sh2::enableAcc(int freq) {
  uint32_t microsec = 1000000 / freq;
  memset(req_buf, 0, SH2_SIZE);
  req_buf[1] = 0x01;  // report id
  req_buf[5] = microsec & 0xff;
  req_buf[6] = (microsec >> 8) & 0xff;
  req_buf[7] = (microsec >> 16) & 0xff;
  req_buf[8] = (microsec >> 24) & 0xff;
  return send(0xfd);
}
int Sh2::enableGyro(int freq) {
  uint32_t microsec = 1000000 / freq;
  memset(req_buf, 0, SH2_SIZE);
  req_buf[1] = 0x02;  // report id
  req_buf[5] = microsec & 0xff;
  req_buf[6] = (microsec >> 8) & 0xff;
  req_buf[7] = (microsec >> 16) & 0xff;
  req_buf[8] = (microsec >> 24) & 0xff;
  return send(0xfd);
}
int Sh2::enableRotation(int freq) {
  uint32_t microsec = 1000000 / freq;
  memset(req_buf, 0, SH2_SIZE);
  req_buf[1] = 0x08;  // report id
  req_buf[5] = microsec & 0xff;
  req_buf[6] = (microsec >> 8) & 0xff;
  req_buf[7] = (microsec >> 16) & 0xff;
  req_buf[8] = (microsec >> 24) & 0xff;
  return send(0xfd);
}

// int Bno085::shtpParse(uint8_t** ptr, int* size) {
//   int ret = 1;
//   uint8_t *start, *end;
//   start = reinterpret_cast<uint8_t*>(
//       strchr(reinterpret_cast<char*>(*ptr), SHTP_HEADER));
//   end = reinterpret_cast<uint8_t*>(
//       strchr(reinterpret_cast<char*>(start), SHTP_HEADER));
//   while (start < end - 1) {
//     uartUnstuffing(&++start, rx_buf++);
//     rxLen++;
//   }
//   shtpRxUnpack(rx_buf, rxLen);
//   //   for (int i = 0; i < size; i++) {
//   //     uartUnstuffing(&++start, rx_buf);
//   //   }
//   *ptr = end + 1;
//   ret = parse(ptr, size - (rxLen + 2));
//   return ret;
// }

void Shtp::shtpRxUnpack(uint8_t* pack, int size) {
  uint16_t pacLen =
      static_cast<uint16_t>(pack[1]) << 8 | static_cast<uint16_t>(pack[0]);
  uint8_t *start = pack + 4, *end = pack + size;
  if (size != pacLen) {
    printf("SHTP wrong length\n");
  }

  switch (pack[2]) {
    case SHTP_CHANNEL_CMD:
#ifdef _DEBUG
      printf("-> SHTP command\n");
#endif
      break;
    case SHTP_CHANNEL_EXE:
#ifdef _DEBUG
      printf("-> SHTP executable\n");
#endif
      if (start[0] == 1) {  // reset complete
        state = IMU_STATE_IDLE;
        printf("-> Hub Reset complete\n");
      }
      break;
    case SHTP_CHANNEL_CTRL:
#ifdef _DEBUG
      printf("-> SHTP: control\n");
#endif
      respUnpack(start, pacLen - 4);
      break;
    case SHTP_CHANNEL_WAKE_REPORT:
#ifdef _DEBUG
      printf("-> SHTP: wake report\n");
#endif
      break;
    case SHTP_CHANNEL_NONWAKE_REPORT:
#ifdef _DEBUG
      printf("-> SHTP: non-wake report\n");
#endif
      dataUnpack(start, pacLen - 4);
      break;
    case SHTP_CHANNEL_GYRO:
#ifdef _DEBUG
      printf("-> SHTP: gyro rotation vector\n");
#endif
      break;
    default:
#ifdef _DEBUG
      printf("Error SHTP Chanel:%d\n", pack[2]);
#endif
      break;
  }
}

int Sh2::respUnpack(uint8_t* buf, int len) {
  int current_size;
  if (len == 0) return 0;

  switch (buf[0]) {
    case 0xF1:
#ifdef _DEBUG
      printf("SH-2: Command Response\n");
#endif
      current_size = 16;
      if ((buf[2] & 0x0f) == 0x04) state = IMU_STATE_IDLE;
      break;
    case 0xF3:
#ifdef _DEBUG
      printf("SH-2: FRS Read Response\n");
#endif
      current_size = 16;
      break;
    case 0xF5:
#ifdef _DEBUG
      printf("SH-2: FRS Write Response\n");
#endif
      current_size = 4;
      break;
    case 0xF8:
#ifdef _DEBUG
      printf("SH-2: Product ID Response\n");
#endif
      current_size = 16;
      break;
    case 0xFC:
#ifdef _DEBUG
      printf("SH-2: Get Feature Response\n");
#endif
      current_size = 17;
      uint32_t rep_period, batch_period;
      rep_period = static_cast<uint32_t>(buf[5]) |
                   static_cast<uint32_t>(buf[6]) << 8 |
                   static_cast<uint32_t>(buf[7]) << 16 |
                   static_cast<uint32_t>(buf[8]) << 24;
      batch_period = static_cast<uint32_t>(buf[9]) |
                     static_cast<uint32_t>(buf[10]) << 8 |
                     static_cast<uint32_t>(buf[11]) << 16 |
                     static_cast<uint32_t>(buf[12]) << 24;
      printf("SH-2:\n  id:%d, %u, %u\n", buf[1], rep_period, batch_period);
      break;

    default:
#ifdef _DEBUG
      printf("Non-impliment SH-2 ID:%02X\n", buf[0]);
#endif
      current_size = len;
      break;
  }
  return respUnpack(buf + current_size, len - current_size);
}

float Bno085::qntofloat(int16_t qN, float pointN) {
  return static_cast<float>(qN) * pointN;
}

int Sh2::dataUnpack(uint8_t* buf, int len) {
  int current_size;
  if (len == 0) return 0;
  switch (buf[0]) {
    case 0x01:  // calibrated acc
#ifdef _DEBUG
      printf("SH-2: Accelerometer data\n");
#endif
      current_size = 10;
      getAccelerometer(buf);
      break;
    case 0x02:  // calibrated gyro
#ifdef _DEBUG
      printf("SH-2: Gyroscope data\n");
#endif
      current_size = 10;
      getGyroscopeCalibrated(buf);
      break;
    case 0x05:  // rotation vector
#ifdef _DEBUG
      printf("SH-2: Rotation Vector data\n");
#endif
      current_size = 14;
      getRotationVector(buf);
      break;
    case 0x08:  // Game Rotation Vector(no mag)
      current_size = 12;
      getRotationVector(buf);
      break;
    case 0xFB:  // Base Timestamp Reference
#ifdef _DEBUG
      printf("SH-2: Base Timestamp Reference data\n");
#endif
      current_size = 5;
      getBaseTimestamp(buf);
      break;
    case 0xFA:  // Timestamp Rebase
#ifdef _DEBUG
      printf("SH-2: Timestamp Rebase data\n");
#endif
      current_size = 5;
      getRebaseTimestamp(buf);
      break;

    default:
      printf("Non-impliment Chanel:%d\n", buf[0]);
      current_size = len;
      break;
  }

  return dataUnpack(buf + current_size, len - current_size);
}

void Bno085::getTimestampNs() {
  struct timespec ts;

  clock_gettime(CLOCK_MONOTONIC, &ts);
  hostTimestamp = static_cast<uint64_t>(ts.tv_sec) * 1000000000ULL +
                  static_cast<uint64_t>(ts.tv_nsec);
}

void Bno085::softReset() {
  uint8_t payload[1] = {1};
  shtpTxPack(SHTP_CHANNEL_EXE, payload, sizeof(payload));
  Shtp::send();
  usleep(5000);
  // rxBuf();
  // rxClear();
}

void Bno085::configure() {
  do {
    usleep(100);
    recvCall();
  } while (state == IMU_STATE_RESETING);

  // #ifdef _DEBUG
  printf("Enable Acc\n");
  // #endif
  enableAcc(100);
  // usleep(2000);
  // #ifdef _DEBUG
  printf("\nEnable Gyro\n");
  // #endif
  enableGyro(100);
  // usleep(2000);
  // #ifdef _DEBUG
  printf("\nEnable Rotation\n");
  // #endif
  enableRotation(100);
  // usleep(2000);
}
void Bno085::recvCall() {
  rxBuf();

  while (Shtp::recv() > 0) {
  }
}

int Bno085::getBaseTimestamp(uint8_t* buf) {
  int64_t dt = static_cast<int64_t>(buf[1]) |
               (static_cast<int64_t>(buf[2]) << 8) |
               (static_cast<int64_t>(buf[3]) << 16) |
               (static_cast<int64_t>(buf[4]) << 24);

  baseTimestamp = hostTimestamp - static_cast<int64_t>(dt) * 100 * 1000;

  return 0;
}
int Bno085::getRebaseTimestamp(uint8_t* buf) {
  int64_t dt = static_cast<int64_t>(buf[1]) |
               (static_cast<int64_t>(buf[2]) << 8) |
               (static_cast<int64_t>(buf[3]) << 16) |
               (static_cast<int64_t>(buf[4]) << 24);
  baseTimestamp = hostTimestamp + static_cast<int64_t>(dt) * 100 * 1000;
  return 0;
}
int Bno085::getAccelerometer(uint8_t* buf) {
  int16_t temp;
  for (size_t i = 0; i < 3; i++) {
    temp = static_cast<int16_t>(buf[4 + i * 2]) |
           (static_cast<int16_t>(buf[4 + i * 2 + 1]) << 8);
    acc[i] = qntofloat(temp, point8);
  }
  sampleTimestamp = baseTimestamp + static_cast<uint64_t>(buf[3]) * 100000;
  // #ifdef _DEBUG
  printf("\nAcc: %4.2f %4.2f %4.2f, %lu\n", acc[0], acc[1], acc[2],
         sampleTimestamp);
  // #endif
  return 0;
}
int Bno085::getGyroscopeCalibrated(uint8_t* buf) {
  int16_t temp;
  for (size_t i = 0; i < 3; i++) {
    temp = static_cast<int16_t>(buf[4 + i * 2]) |
           (static_cast<int16_t>(buf[4 + i * 2 + 1]) << 8);
    gyro[i] = qntofloat(temp, point9);
  }
  sampleTimestamp = hostTimestamp + static_cast<uint64_t>(buf[3]) * 100000;
  // #ifdef _DEBUG
  printf("\nGyro: %6.5f %6.5f %6.5f, %lu\n", gyro[0], gyro[1], gyro[2],
         sampleTimestamp);
  // #endif
  return 0;
}
int Bno085::getRotationVector(uint8_t* buf) {
  // i,j,k,w
  int16_t temp;
  for (size_t i = 0; i < 4; i++) {
    temp = static_cast<int16_t>(buf[4 + i * 2]) |
           (static_cast<int16_t>(buf[4 + i * 2 + 1]) << 8);
    rotation[i] = qntofloat(temp, point14);
  }
  sampleTimestamp = hostTimestamp + static_cast<uint64_t>(buf[3]) * 100000;

  dataSyncAction();

  // #ifdef _DEBUG
  printf("\nRotation: %4.3f %4.3f %4.3f %4.3f, %lu\n", rotation[0], rotation[1],
         rotation[2], rotation[3], sampleTimestamp);
  quat2eular(rotation[1], rotation[2], rotation[3], rotation[0]);
  // #endif
  return 0;
}
void Bno085::quat2eular(float w, float x, float y, float z) {
  float roll, pitch, yaw;
  // Roll
  float sinr = 2.0f * (w * x + y * z);
  float cosr = 1.0f - 2.0f * (x * x + y * y);
  roll = std::atan2(sinr, cosr);

  // Pitch
  float sinp = 2.0f * (w * y - z * x);
  sinp = fmaxf(-1.0f, fminf(1.0f, sinp));
  pitch = std::asin(sinp);

  // Yaw
  float siny = 2.0f * (w * z + x * y);
  float cosy = 1.0f - 2.0f * (y * y + z * z);
  yaw = std::atan2(siny, cosy);
  printf("Eular: %5.2f,%5.2f,%5.2f\n", roll * 180.0f / M_PI,
         pitch * 180.0f / M_PI, yaw * 180.0f / M_PI);
}
void Bno085::dataSyncAction() {
  // acc, gyro, rotation ready to go
}
#ifdef _UART
#include <asm/ioctls.h>
#include <asm/termbits.h>
#include <fcntl.h>
#include <sys/ioctl.h>
#endif
int Uart::openPort() {
#ifdef _UART
  char device[] = "/dev/ttyTHS0";

  int fd = ::open(device, O_RDWR | O_NOCTTY | O_NONBLOCK);
  if (fd < 0) {
    printf("Open Failed\n");
    return fd;
  } else {
    printf("Open success: %s\n", device);
  }
  usleep(500);
  struct termios2 tty{};
  if (ioctl(fd, TCGETS2, &tty) < 0) {
    perror("TCGETS2");
    ::close(fd);
    return -1;
  }

  // Raw mode
  tty.c_iflag &=
      ~(IGNBRK | BRKINT | PARMRK | ISTRIP | INLCR | IGNCR | ICRNL | IXON);
  tty.c_oflag &= ~OPOST;
  tty.c_lflag &= ~(ECHO | ECHONL | ICANON | ISIG | IEXTEN);

  tty.c_cflag &= ~(CSIZE | PARENB | CSTOPB | CRTSCTS);
  tty.c_cflag |= CS8 | CLOCAL | CREAD;

  // Custom baud rate: 3,000,000 baud
  tty.c_cflag &= ~CBAUD;
  tty.c_cflag |= BOTHER;
  tty.c_ispeed = 3000000;
  tty.c_ospeed = 3000000;

  if (ioctl(fd, TCSETS2, &tty) < 0) {
    perror("TCSETS2");
    closePort();
    return -1;
  }
  usleep(500);
  // Read back the settings for verification
  struct termios2 check{};
  if (ioctl(fd, TCGETS2, &check) < 0) {
    perror("TCGETS2 verify");
    ::close(fd);
    return -1;
  }

  if (check.c_ispeed != 3000000 || check.c_ospeed != 3000000) {
    fprintf(stderr, "Warning: UART speed differs from requested 3000000\n");
  }
  usleep(500);
  if (ioctl(fd, TCFLSH, TCIOFLUSH) < 0) {
    perror("TCFLSH");
  }
  usleep(500);
  if (ioctl(fd, TCFLSH, TCIOFLUSH) < 0) {
    perror("TCFLSH");
  }
  usleep(500);
  return fd;
#endif
  return -1;
}
void Uart::closePort() {
  if (fd >= 0) {
    fd = -1;
  }
  ::close(fd);
}

#ifndef _UART
uint8_t* rxPtr = NULL;
int testLen = 0;
int Bno085::rxBuf() {
  rxLen(UART_SIZE - rxConsumed > testLen ? testLen : UART_SIZE - rxConsumed);
  ::memmove(rxPtr(), rxPtr, rxLen());
  Uart::rxBuf();
  return 0;
}
#endif
int main() {
  Bno085 imu = Bno085();
#ifndef _UART
  uint8_t test_data[] = {
      0x7E, 0x01, 0x14, 0x01, 0x00, 0x00, 0x00, 0x01, 0x04, 0x00, 0x00, 0x00,
      0x00, 0x80, 0x06, 0x31, 0x2E, 0x30, 0x2E, 0x30, 0x00, 0x02, 0x02, 0x00,
      0x01, 0x03, 0x02, 0xFF, 0x7F, 0x04, 0x02, 0x00, 0x01, 0x05, 0x02, 0xFF,
      0x7F, 0x08, 0x05, 0x53, 0x48, 0x54, 0x50, 0x00, 0x06, 0x01, 0x00, 0x09,
      0x08, 0x63, 0x6F, 0x6E, 0x74, 0x72, 0x6F, 0x6C, 0x00, 0x01, 0x04, 0x01,
      0x00, 0x00, 0x00, 0x08, 0x0B, 0x65, 0x78, 0x65, 0x63, 0x75, 0x74, 0x61,
      0x62, 0x6C, 0x65, 0x00, 0x06, 0x01, 0x01, 0x09, 0x07, 0x64, 0x65, 0x76,
      0x69, 0x63, 0x65, 0x00, 0x01, 0x04, 0x02, 0x00, 0x00, 0x00, 0x08, 0x0A,
      0x73, 0x65, 0x6E, 0x73, 0x6F, 0x72, 0x68, 0x75, 0x62, 0x00, 0x06, 0x01,
      0x02, 0x09, 0x08, 0x63, 0x6F, 0x6E, 0x74, 0x72, 0x6F, 0x6C, 0x00, 0x06,
      0x01, 0x03, 0x09, 0x0C, 0x69, 0x6E, 0x70, 0x75, 0x74, 0x4E, 0x6F, 0x72,
      0x6D, 0x61, 0x6C, 0x00, 0x07, 0x01, 0x04, 0x09, 0x0A, 0x69, 0x6E, 0x70,
      0x75, 0x74, 0x57, 0x61, 0x6B, 0x65, 0x00, 0x06, 0x01, 0x05, 0x09, 0x0C,
      0x69, 0x6E, 0x70, 0x75, 0x74, 0x47, 0x79, 0x72, 0x6F, 0x52, 0x76, 0x00,
      0x80, 0x06, 0x31, 0x2E, 0x31, 0x2E, 0x30, 0x00, 0x81, 0x64, 0xF8, 0x10,
      0xF5, 0x04, 0xF3, 0x10, 0xF1, 0x10, 0xFB, 0x05, 0xFA, 0x05, 0xFC, 0x11,
      0xEF, 0x02, 0x01, 0x0A, 0x02, 0x0A, 0x03, 0x0A, 0x04, 0x0A, 0x05, 0x0E,
      0x06, 0x0A, 0x07, 0x10, 0x08, 0x0C, 0x09, 0x0E, 0x0A, 0x08, 0x0B, 0x08,
      0x0C, 0x06, 0x0D, 0x06, 0x0E, 0x06, 0x0F, 0x10, 0x10, 0x05, 0x11, 0x0C,
      0x12, 0x06, 0x13, 0x06, 0x14, 0x10, 0x15, 0x10, 0x16, 0x10, 0x17, 0x00,
      0x18, 0x08, 0x19, 0x06, 0x1A, 0x00, 0x1B, 0x00, 0x1C, 0x06, 0x1D, 0x00,
      0x1E, 0x10, 0x1F, 0x00, 0x20, 0x00, 0x21, 0x00, 0x22, 0x00, 0x23, 0x00,
      0x24, 0x00, 0x25, 0x00, 0x26, 0x00, 0x27, 0x00, 0x28, 0x0E, 0x29, 0x0C,
      0x2A, 0x0E, 0x7E, 0x7E, 0x01, 0x14, 0x00, 0x02, 0x00, 0xF1, 0x00, 0x84,
      0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
      0x00, 0x7E, 0x7E, 0x01, 0x05, 0x00, 0x01, 0x00, 0x01, 0x7E};
  rxPtr = test_data;
  testLen = sizeof(test_data);

  imu.configure();
  imu.recvCall();
#else
  usleep(2000);
  imu.softReset();
  imu.configure();
  while (1) {
    imu.recvCall();
    usleep(100);
  }

#endif
  return 0;
}
