#!/bin/sh

### parameter
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CONFIG_DIR="$SCRIPT_DIR/script_cfgs"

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

#--- Stop SocketCAN process ---#
for cfg_file in $CONFIG_DIR/dev_*.sh; do
    unset enable socket_name
    . "$cfg_file"

    if [ "$enable" = "0" ]; then
        continue
    fi

    #--- Stop SocketCAN ---#
    for name in $socket_name; do
        echo "stop $name"
        if command -v ifconfig >/dev/null 2>&1
        then
            sudo ifconfig ${name} down
            sudo tc qdisc del dev ${name} root
        elif command -v ip >/dev/null 2>&1
        then
            sudo ip link set ${name} down
            sudo tc qdisc del dev ${name} root
        else
            echo "ip & ifconfig command could not be found"
        fi
    done
done

sudo pkill -2 emucd_64
sleep 0.2
sudo rmmod emuc2socketcan
#rm /lib/modules/$(uname -r)/kernel/drivers/net/can/emuc2socketcan.ko
