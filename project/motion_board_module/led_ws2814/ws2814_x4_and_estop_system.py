import spidev
import time
import sys
import os
import select
import tty
import termios

# --- 設定區 ---
NUM_LEDS = 4  # 實體 4 顆 SK6812 / WS2814 (RGBW) LED
SPI_BUS = 0
SPI_DEVICE = 0

# 定義顏色清單 (R, G, B)
COLOR_PALETTE = [
    (255, 0, 0), (0, 255, 0), (0, 0, 255), 
    (255, 255, 0), (255, 0, 255), (0, 255, 255), (255, 255, 255)
]

# 初始化 SPI
spi = spidev.SpiDev()
spi.open(SPI_BUS, SPI_DEVICE)
spi.max_speed_hz = 2400000  # 2.4MHz 黃金通訊頻率

def send_to_leds(intensity_list, current_color):
    """SK6812 / WS2814 (RGBW) 專用 32-bit SPI 驅動函式"""
    tx_data = []
    base_r, base_g, base_b = current_color
    
    for intensity in intensity_list:
        r, g, b = int(base_r * intensity), int(base_g * intensity), int(base_b * intensity)
        for byte in [r, g, b, 0x00]:  # R, G, B, W
            for i in range(7, -1, -1):
                tx_data.append(0xE0 if byte & (1 << i) else 0x80)
                
    tx_data.extend([0x00] * 150)
    spi.xfer2(tx_data)

def is_key_pressed():
    """非阻塞檢查是否有鍵盤按鍵按下"""
    return select.select([sys.stdin], [], [], 0) == ([sys.stdin], [], [])

def prompt_mode_select():
    """模式選擇選單"""
    print("\n\n--- 🎛️ 模式選擇選單 ---")
    print("  [1] 🌬️ 幻彩呼吸燈 (Breathing)")
    print("  [2] 🚨 霹靂燈 (Knight Rider Scanner)")
    mode_input = input("請選擇模式 (1/2): ").strip()
    return mode_input if mode_input in ['1', '2'] else '1'

def prompt_speed_select(mode_name):
    """秒速設定選單"""
    try:
        user_input = input(f"\n請輸入【{mode_name}】一次來回所需的秒數: ").strip()
        val = float(user_input)
        return val if val > 0 else 2.0
    except ValueError:
        return 2.0

if __name__ == "__main__":
    print("=== 🛠️ WS2814 雙模式控制系統 (E-Stop 停用版) ===")
    
    # 初始選單設定
    led_mode = prompt_mode_select()
    mode_name = "呼吸燈模式" if led_mode == '1' else "霹靂燈模式"
    total_cycle_time = prompt_speed_select(mode_name)

    print("\n" + "="*50)
    print(f"✅ 系統啟動中 | 模式: 【{mode_name}】 | 速度: {total_cycle_time}秒")
    print("💡 【控制熱鍵提示】在執行過程中隨時按下：")
    print("   按 'm' 鍵 -> 重選模式")
    print("   按 's' 鍵 -> 修改秒數")
    print("   按 'c' 鍵 -> 切換顏色")
    print("="*50 + "\n")

    color_index = 0
    spinner = ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏']
    spinner_index = 0

    # 設置 Terminal 為原始模式（用於抓取單一按鍵）
    old_settings = termios.tcgetattr(sys.stdin)
    tty.setcbreak(sys.stdin.fileno())

    try:
        while True:
            # -----------------------------------------------------
            # ⌨️ 1. 即時鍵盤事件監聽
            # -----------------------------------------------------
            if is_key_pressed():
                key = sys.stdin.read(1).lower()
                
                # 恢復 Terminal 正常模式以讀取 input
                termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old_settings)
                
                if key == 'm':  # 重選模式
                    led_mode = prompt_mode_select()
                    mode_name = "呼吸燈模式" if led_mode == '1' else "霹靂燈模式"
                    print(f"\n✅ 模式已更新為：【{mode_name}】")
                elif key == 's':  # 修改秒數
                    total_cycle_time = prompt_speed_select(mode_name)
                    print(f"\n✅ 秒數已更新為：{total_cycle_time} 秒/次")
                elif key == 'c':  # 手動換色
                    color_index = (color_index + 1) % len(COLOR_PALETTE)
                    print(f"\n✅ 已手動切換至下一個顏色")

                print("\n繼續運作中... (按 'm' 重選模式, 's' 改秒數)\n")
                # 重新設回原始模式
                tty.setcbreak(sys.stdin.fileno())

            # -----------------------------------------------------
            # 2. 正常執行燈效 logic (E-Stop 停用)
            # -----------------------------------------------------
            status_str = "\033[32mRUNNING (E-Stop 停用)\033[0m"
            current_rgb = COLOR_PALETTE[color_index]
            
            # --- 燈效 1：呼吸燈模式 ---
            if led_mode == '1':
                step = 0.02
                delay_speed = total_cycle_time / ((1.0 / step) * 2)
                
                # 吸氣
                for i in range(50):
                    if is_key_pressed(): break
                    icon = spinner[spinner_index % len(spinner)]
                    spinner_index += 1
                    sys.stdout.write(f"\r{icon} [{time.strftime('%X')}] 狀態: {status_str} | LED: 🌬️ 呼吸燈 [{total_cycle_time}s] (按m重選/s改速)")
                    sys.stdout.flush()
                    send_to_leds([i/50.0] * NUM_LEDS, current_rgb)
                    time.sleep(delay_speed)
                
                # 吐氣
                for i in range(50, -1, -1):
                    if is_key_pressed(): break
                    icon = spinner[spinner_index % len(spinner)]
                    spinner_index += 1
                    sys.stdout.write(f"\r{icon} [{time.strftime('%X')}] 狀態: {status_str} | LED: 🌬️ 呼吸燈 [{total_cycle_time}s] (按m重選/s改速)")
                    sys.stdout.flush()
                    send_to_leds([i/50.0] * NUM_LEDS, current_rgb)
                    time.sleep(delay_speed)

            # --- 燈效 2：霹靂燈模式 ---
            else:
                scan_path = [0, 1, 2, 3, 2, 1]
                delay_speed = total_cycle_time / len(scan_path)
                
                for pos in scan_path:
                    if is_key_pressed(): break
                    
                    intensities = [0.0] * NUM_LEDS
                    intensities[pos] = 1.0  # 主亮點
                    if pos - 1 >= 0: intensities[pos - 1] = 0.15
                    if pos + 1 < NUM_LEDS: intensities[pos + 1] = 0.15
                    
                    icon = spinner[spinner_index % len(spinner)]
                    spinner_index += 1
                    sys.stdout.write(f"\r{icon} [{time.strftime('%X')}] 狀態: {status_str} | LED: 🚨 霹靂燈位置:[{pos+1}/4] [{total_cycle_time}s] (按m重選/s改速)")
                    sys.stdout.flush()
                    
                    send_to_leds(intensities, current_color=current_rgb)
                    time.sleep(delay_speed)

            # 循環完成後自動切換顏色 (若無按鍵觸發)
            if not is_key_pressed():
                color_index = (color_index + 1) % len(COLOR_PALETTE)

    except KeyboardInterrupt:
        print("\n\n程式已手動停止")
    finally:
        # 恢復 Terminal 設定
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old_settings)
        send_to_leds([0.0] * NUM_LEDS, (0, 0, 0))  # 熄滅燈條
        spi.close()
        print("資源與 Terminal 設定已安全釋放。")
