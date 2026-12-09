#!/usr/bin/env python3

import os
import time
import tkinter as tk
from tkinter import ttk, messagebox


PWM_CHANNEL = 0

PWM_CONFIG = {
    "LED 1 (Front)": {
        "chip": "/sys/class/pwm/pwmchip3",
        "pin": "K57 / Pin 13",
        "pwm": "PWM8",
    },
    "LED 2 (Rear)": {
        "chip": "/sys/class/pwm/pwmchip0",
        "pin": "H52 / Pin 15",
        "pwm": "PWM1",
    },
}

DEFAULT_FREQ_HZ = 1000
DEFAULT_BRIGHTNESS = 50


def write_file(path, value):
    with open(path, "w") as f:
        f.write(str(value))


def read_int(path):
    with open(path, "r") as f:
        return int(f.read().strip())


class PWMController:
    def __init__(self, chip, channel=0):
        self.chip = chip
        self.channel = channel
        self.pwm_path = f"{chip}/pwm{channel}"

    def ensure_exported(self):
        if os.path.exists(self.pwm_path):
            return

        try:
            write_file(f"{self.chip}/export", self.channel)
        except OSError as e:
            # EBUSY 有時表示已經被 sysfs export，
            # 但 pwm0 尚未完成建立。
            if e.errno != 16:
                raise

        for _ in range(100):
            if os.path.exists(self.pwm_path):
                return
            time.sleep(0.01)

        raise RuntimeError(
            f"PWM channel export failed: {self.pwm_path}"
        )

    def configure(self, freq_hz):
        if freq_hz <= 0:
            raise ValueError("PWM frequency must be greater than 0")

        self.ensure_exported()

        period_ns = int(1_000_000_000 / freq_hz)

        enable_path = f"{self.pwm_path}/enable"
        period_path = f"{self.pwm_path}/period"
        duty_path = f"{self.pwm_path}/duty_cycle"

        # 停止 PWM
        try:
            write_file(enable_path, 0)
        except OSError:
            pass

        old_period = read_int(period_path)
        old_duty = read_int(duty_path)

        #
        # 全新的 PWM：
        # period == 0 時不能先寫 duty_cycle
        #
        if old_period == 0:
            write_file(period_path, period_ns)
            write_file(duty_path, 0)

        else:
            #
            # Linux PWM 要求：
            # duty_cycle <= period
            #
            # 如果新的 period 比舊 duty 還短，
            # 必須先將 duty 清成 0。
            #
            if old_duty > period_ns:
                write_file(duty_path, 0)

            write_file(period_path, period_ns)
            write_file(duty_path, 0)

        return period_ns

    def set_brightness(self, freq_hz, brightness):
        brightness = max(0.0, min(100.0, brightness))

        period_ns = self.configure(freq_hz)

        duty_ns = int(period_ns * brightness / 100.0)

        write_file(
            f"{self.pwm_path}/duty_cycle",
            duty_ns
        )

        # 即使 brightness = 0，也保持 enable=1，
        # 讓 PWM pin 維持 Low。
        write_file(
            f"{self.pwm_path}/enable",
            1
        )

        return period_ns, duty_ns

    def off(self):
        self.ensure_exported()

        period = read_int(
            f"{self.pwm_path}/period"
        )

        # period=0 時不要先寫 duty_cycle，
        # 這是 Tegra PWM driver 的特殊情況。
        if period > 0:
            write_file(
                f"{self.pwm_path}/duty_cycle",
                0
            )

            write_file(
                f"{self.pwm_path}/enable",
                1
            )

    def get_state(self):
        self.ensure_exported()

        period = read_int(
            f"{self.pwm_path}/period"
        )

        duty = read_int(
            f"{self.pwm_path}/duty_cycle"
        )

        enable = read_int(
            f"{self.pwm_path}/enable"
        )

        if period > 0:
            freq = 1_000_000_000 / period
            brightness = duty / period * 100
        else:
            freq = 0
            brightness = 0

        return {
            "period": period,
            "duty": duty,
            "enable": enable,
            "freq": freq,
            "brightness": brightness,
        }


class LEDPanel(ttk.LabelFrame):
    def __init__(
        self,
        parent,
        name,
        controller,
        pin,
        pwm_name
    ):
        super().__init__(
            parent,
            text=f"{name} - {pwm_name} - {pin}",
            padding=10
        )

        self.name = name
        self.controller = controller

        self.freq_var = tk.IntVar(
            value=DEFAULT_FREQ_HZ
        )

        self.brightness_var = tk.DoubleVar(
            value=DEFAULT_BRIGHTNESS
        )

        self.status_var = tk.StringVar(
            value="Not initialized"
        )

        self.create_widgets()

    def create_widgets(self):
        # Frequency
        ttk.Label(
            self,
            text="PWM Frequency:"
        ).grid(
            row=0,
            column=0,
            sticky="w"
        )

        self.freq_spin = ttk.Spinbox(
            self,
            from_=200,
            to=2000,
            increment=100,
            textvariable=self.freq_var,
            width=10
        )

        self.freq_spin.grid(
            row=0,
            column=1,
            padx=5,
            sticky="w"
        )

        ttk.Label(
            self,
            text="Hz"
        ).grid(
            row=0,
            column=2,
            sticky="w"
        )

        # Brightness label
        ttk.Label(
            self,
            text="Brightness:"
        ).grid(
            row=1,
            column=0,
            sticky="w",
            pady=(10, 0)
        )

        self.brightness_label = ttk.Label(
            self,
            text=f"{DEFAULT_BRIGHTNESS}%"
        )

        self.brightness_label.grid(
            row=1,
            column=2,
            sticky="w",
            pady=(10, 0)
        )

        # Brightness slider
        self.slider = ttk.Scale(
            self,
            from_=0,
            to=100,
            orient="horizontal",
            variable=self.brightness_var,
            command=self.on_slider
        )

        self.slider.grid(
            row=2,
            column=0,
            columnspan=3,
            sticky="ew",
            pady=5
        )

        # Buttons
        button_frame = ttk.Frame(self)

        button_frame.grid(
            row=3,
            column=0,
            columnspan=3,
            sticky="ew",
            pady=5
        )

        ttk.Button(
            button_frame,
            text="Apply",
            command=self.apply
        ).pack(
            side="left",
            padx=3
        )

        ttk.Button(
            button_frame,
            text="OFF",
            command=self.off
        ).pack(
            side="left",
            padx=3
        )

        ttk.Button(
            button_frame,
            text="Refresh",
            command=self.refresh
        ).pack(
            side="left",
            padx=3
        )

        # Status
        ttk.Label(
            self,
            textvariable=self.status_var,
            relief="sunken",
            anchor="w"
        ).grid(
            row=4,
            column=0,
            columnspan=3,
            sticky="ew",
            pady=(10, 0)
        )

        self.columnconfigure(1, weight=1)

    def on_slider(self, value):
        brightness = float(value)

        self.brightness_label.config(
            text=f"{brightness:.0f}%"
        )

    def apply(self, show_error=True):
        try:
            freq = int(self.freq_var.get())
            brightness = float(
                self.brightness_var.get()
            )

            period, duty = (
                self.controller.set_brightness(
                    freq,
                    brightness
                )
            )

            self.status_var.set(
                f"ON | "
                f"{freq} Hz | "
                f"{brightness:.1f}% | "
                f"period={period} ns | "
                f"duty={duty} ns"
            )

            return True

        except Exception as e:
            self.status_var.set(
                f"ERROR: {e}"
            )

            if show_error:
                messagebox.showerror(
                    self.name,
                    str(e)
                )

            return False

    def off(self):
        try:
            self.controller.off()

            self.brightness_var.set(0)
            self.brightness_label.config(
                text="0%"
            )

            self.refresh()

        except Exception as e:
            messagebox.showerror(
                self.name,
                str(e)
            )

    def refresh(self):
        try:
            state = self.controller.get_state()

            self.status_var.set(
                f"enable={state['enable']} | "
                f"{state['freq']:.1f} Hz | "
                f"{state['brightness']:.1f}% | "
                f"period={state['period']} ns | "
                f"duty={state['duty']} ns"
            )

        except Exception as e:
            self.status_var.set(
                f"ERROR: {e}"
            )


class LEDControlGUI(tk.Tk):
    def __init__(self):
        super().__init__()

        self.title(
            "Jetson AGX Orin Dual PWM LED Controller"
        )

        self.geometry("650x580")
        self.resizable(True, True)

        self.create_widgets()

    def create_widgets(self):
        title = ttk.Label(
            self,
            text="Dual PWM LED Controller",
            font=("Arial", 18, "bold")
        )

        title.pack(
            pady=(15, 5)
        )

        ttk.Label(
            self,
            text="\n".join(
                f"{name}: {cfg['pin']} / {cfg['pwm']} / {os.path.basename(cfg['chip'])}"
                for name, cfg in PWM_CONFIG.items()
            )
        ).pack(
            pady=(0, 10)
        )

        self.panels = []

        for name, cfg in PWM_CONFIG.items():
            controller = PWMController(
                cfg["chip"],
                PWM_CHANNEL
            )

            panel = LEDPanel(
                self,
                name,
                controller,
                cfg["pin"],
                cfg["pwm"]
            )

            panel.pack(
                fill="x",
                padx=15,
                pady=7
            )

            self.panels.append(panel)

        # Global controls
        global_frame = ttk.LabelFrame(
            self,
            text="Both LEDs",
            padding=(10, 10)
        )
        
        global_frame.pack(
            fill="x",
            padx=15,
            pady=(8, 15)
        )
        
        ttk.Button(
            global_frame,
            text="Apply Both",
            width=14,
            command=self.apply_both
        ).pack(
            side="left",
            padx=5,
            pady=5
        )
        
        ttk.Button(
            global_frame,
            text="OFF Both",
            width=14,
            command=self.off_both
        ).pack(
            side="left",
            padx=5,
            pady=5
        )
        
        ttk.Button(
            global_frame,
            text="Refresh Both",
            width=14,
            command=self.refresh_both
        ).pack(
            side="left",
            padx=5,
            pady=5
        )
        
        ttk.Button(
            global_frame,
            text="Exit",
            width=10,
            command=self.destroy
        ).pack(
            side="right",
            padx=5,
            pady=5
        )

    def apply_both(self):
        errors = []

        for panel in self.panels:
            if not panel.apply(show_error=False):
                errors.append(
                    panel.status_var.get()
                )

        if errors:
            messagebox.showerror(
                "PWM Error",
                "\n".join(errors)
            )

    def off_both(self):
        errors = []

        for panel in self.panels:
            try:
                panel.controller.off()
                panel.brightness_var.set(0)
                panel.brightness_label.config(
                    text="0%"
                )
                panel.refresh()

            except Exception as e:
                errors.append(
                    f"{panel.name}: {e}"
                )

        if errors:
            messagebox.showerror(
                "PWM Error",
                "\n".join(errors)
            )

    def refresh_both(self):
        for panel in self.panels:
            panel.refresh()


def main():
    # Run GUI as a normal user.
    # PWM sysfs access is controlled by the gpio group.
    app = LEDControlGUI()
    app.mainloop()


if __name__ == "__main__":
    main()
