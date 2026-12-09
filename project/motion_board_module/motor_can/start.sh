#!/bin/sh

### parameter
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CONFIG_DIR="$SCRIPT_DIR/script_cfgs"
IS_FIRST=1

### step
#--- Check device configs ---#
cd $CONFIG_DIR
./check_cfgs.sh
RET=$?

if [ $RET -ne 0 ]; then
    cd $SCRIPT_DIR
    exit 1
fi

cd $SCRIPT_DIR

#--- Start SocketCAN process ---#
for cfg_file in $CONFIG_DIR/dev_*.sh; do
    unset enable dev_name socket_name baudrate datarate fd_mode error_type
    . "$cfg_file"

    if [ "$enable" = "0" ]; then
        continue
    fi

    #--- Load modules on first boot ---#
    if [ "$IS_FIRST" -eq 1 ]; then
        sudo pkill -2 emucd_64
        sleep 0.2
        sudo rmmod emuc2socketcan
        # sudo insmod emuc2socketcan.ko
        sudo cp emuc2socketcan.ko /lib/modules/$(uname -r)/kernel/drivers/net/can
        sudo depmod -a
        sudo modprobe emuc2socketcan
        IS_FIRST=0
    fi

    #--- Execute utility & Start SocketCAN ---#
    echo "start $dev_name (port: $socket_name)"

    set -- $socket_name
    if [ $# -eq 1 ]; then
        sudo ./emucd_64 -f${fd_mode} -s${baudrate} -d${datarate} -e${error_type} ${dev_name} ${socket_name} "${dev_name}(unused)"
    else
        sudo ./emucd_64 -f${fd_mode} -s${baudrate} -d${datarate} -e${error_type} ${dev_name} ${socket_name}
    fi

    for name in $socket_name; do
        if command -v ifconfig >/dev/null 2>&1
        then
            sudo ifconfig ${name} txqueuelen 1000
            sudo tc qdisc add dev ${name} root handle 1: pfifo
            sudo ifconfig ${name} up
        elif command -v ip >/dev/null 2>&1
        then
            sudo ip link set ${name} txqueuelen 1000
            sudo tc qdisc add dev ${name} root handle 1: pfifo
            sudo ip link set ${name} up
        else
            echo "ip & ifconfig command could not be found"
        fi
    done
done
