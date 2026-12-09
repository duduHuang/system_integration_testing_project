#!/bin/sh

### parameter
CONFIG_DIR="."
TMP_DEV_LIST="./tmp_dev_list.txt"
TMP_SOCKET_LIST="./tmp_socket_list.txt"
RET=0

### step
# 清空暫存檔
> "$TMP_DEV_LIST"
> "$TMP_SOCKET_LIST"

echo "start to check config ..."

for config_file in "$CONFIG_DIR"/dev_*.sh; do
    unset enable dev_name socket_name

    . "$config_file"

    if [ "$enable" = "0" ]; then
        continue
    fi

    # --- check dev_name ---
    if [ -z "$dev_name" ]; then
        echo "$config_file: dev_name is missing"
        RET=1
        break
    fi

    if grep -qx "$dev_name" "$TMP_DEV_LIST"; then
        echo "$config_file: dev_name is conflict"
        RET=2
        break
    fi
    echo "$dev_name" >> "$TMP_DEV_LIST"

    # --- check socket_name ---
    for sock in $socket_name; do
        if grep -qx "$sock" "$TMP_SOCKET_LIST"; then
            echo "$config_file: socket_name is conflict"
            RET=3
            break 2
        fi
        echo "$sock" >> "$TMP_SOCKET_LIST"
    done
done

rm $TMP_DEV_LIST
rm $TMP_SOCKET_LIST

if [ "$RET" -ne 0 ]; then
    echo "config check failed !!!"
    exit "$RET"
else
    echo "config check passed !!!"
    exit 0
fi