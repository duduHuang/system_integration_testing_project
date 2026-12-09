#!/bin/sh

### parameter
enable=1                      # 0: Disable, 1: Enable
dev_name="ttyACM0"            # device name
socket_name="can1 can4" # socket name, If there is only one CAN port, just fill in a name.
baudrate="9"                  # 0~3: support FW version >= 03.00
                              # example=> 7 : CAN0 baudrate=500 KBPS, CAN1 baudrate=500 KBPS
                              #        => 76: CAN0 baudrate=500 KBPS, CAN1 baudrate=250 KBPS
                              # 0: 5   KBPS, 1: 10  KBPS,  2: 20  KBPS, 3: 50  KBPS,
                              # 4: 100 KBPS, 5: 125 KBPS,  6: 250 KBPS, 7: 500 KBPS,
                              # 8: 800 KBPS, 9: 1 MBPS,   A: 400 KBPS, B: CUSTOM_OPT_0, C: CUSTOM_OPT_1
datarate="4"                  # 2: 2 MBPS, 4: 4 MBPS,  5: 5 MBPS
                              # example=> 2 : CAN0 datarate=2 MBPS, CAN1 datarate=2 MBPS
                              #        => 25: CAN0 datarate=2 MBPS, CAN1 datarate=5 MBPS
fd_mode="0"                   # 0: Disable CAN FD mode (aka CAN2.0B only), 1:Enable CAN FD mode (downward compatibility CAN2.0B)
                              # example=> 1 : CAN0=FD mode, CAN1=FD mode
                              #        => 10: CAN0=FD mode, CAN1=CAN2.0B
error_type="0"                # 0: EMUC_DIS_ALL, 1: EMUC_EE_ERR, 2: EMUC_BUS_ERR, 3: EMUC_EN_ALL
