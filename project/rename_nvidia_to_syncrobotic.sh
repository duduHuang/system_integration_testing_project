#!/bin/bash
# On the Jetson: sudo bash rename_nvidia_to_syncrobotic.sh
# Schedules the change for the next boot; does not reboot automatically.
set -euo pipefail
export LC_ALL=C

old_user=nvidia
new_user=syncrobotic
new_home=/home/syncrobotic
state_dir=/var/lib/syr-account-rename
worker=/usr/local/sbin/syr-account-rename
unit=syr-account-rename.service

die() { echo "ERROR: $*" >&2; exit 1; }
[ "${EUID}" -eq 0 ] || die "Run with sudo: sudo bash $0"
for tool in getent id usermod groupmod chpasswd systemctl pgrep; do
    command -v "${tool}" >/dev/null || die "Missing command: ${tool}"
done

if [ "${1:-}" = "--apply" ]; then
    [ -f "${state_dir}/uid" ] || die "Saved UID not found."
    expected_uid=$(cat "${state_dir}/uid")
    if pgrep -u "${expected_uid}" >/dev/null; then
        die "User processes are still running; account was not changed. Check service ordering."
    fi
    if id "${old_user}" >/dev/null 2>&1; then
        [ "$(id -u "${old_user}")" = "${expected_uid}" ] || die "Source UID changed."
        if id "${new_user}" >/dev/null 2>&1; then
            die "Destination account already exists."
        fi
        usermod -l "${new_user}" "${old_user}"
    fi
    [ "$(id -u "${new_user}")" = "${expected_uid}" ] || die "Destination UID mismatch."

    # The UID/GID and supplementary memberships remain intact.
    primary_gid=$(id -g "${new_user}")
    if getent group "${old_user}" >/dev/null; then
        old_gid=$(getent group "${old_user}" | cut -d: -f3)
        if [ "${old_gid}" = "${primary_gid}" ] && ! getent group "${new_user}" >/dev/null; then
            groupmod -n "${new_user}" "${old_user}"
        fi
    fi

    current_home=$(getent passwd "${new_user}" | cut -d: -f6)
    if [ "${current_home}" != "${new_home}" ]; then
        [ ! -e "${new_home}" ] || die "Destination home already exists: ${new_home}"
        usermod -d "${new_home}" -m "${new_user}"
    fi
    printf '%s:%s\n' "${new_user}" 'syncrobotic' | chpasswd

    # Update standard desktop autologin entries, if present.
    for config in /etc/gdm3/custom.conf /etc/gdm3/daemon.conf \
                  /etc/lightdm/lightdm.conf /etc/lightdm/lightdm.conf.d/*.conf; do
        [ -f "${config}" ] || continue
        sed -i -E \
            -e 's/^([[:space:]]*AutomaticLogin[[:space:]]*=[[:space:]]*)nvidia([[:space:]]*)$/\1syncrobotic\2/' \
            -e 's/^([[:space:]]*autologin-user[[:space:]]*=[[:space:]]*)nvidia([[:space:]]*)$/\1syncrobotic\2/' \
            "${config}"
    done
    if [ -f /var/spool/cron/crontabs/nvidia ] && [ ! -e /var/spool/cron/crontabs/syncrobotic ]; then
        mv /var/spool/cron/crontabs/nvidia /var/spool/cron/crontabs/syncrobotic
    fi
    touch "${state_dir}/complete"
    systemctl disable "${unit}"
    echo "Account renamed to syncrobotic; password updated; home: ${new_home}."
    exit 0
fi

[ "$#" -eq 0 ] || die "Usage: sudo bash $0"
[ -d /run/systemd/system ] || die "This script requires a running systemd system."
id "${old_user}" >/dev/null 2>&1 || die "Source account nvidia does not exist."
if id "${new_user}" >/dev/null 2>&1; then
    die "Account syncrobotic already exists; refusing to merge accounts."
fi
[ ! -e "${new_home}" ] || die "Destination home already exists: ${new_home}"
[ "$(getent passwd "${old_user}" | cut -d: -f6)" = /home/nvidia ] || die "Expected source home /home/nvidia."

umask 077
install -d -m 700 "${state_dir}"
if [ ! -d "${state_dir}/backup" ]; then
    install -d -m 700 "${state_dir}/backup"
    cp -a /etc/passwd /etc/shadow /etc/group /etc/gshadow "${state_dir}/backup/"
fi
id -u "${old_user}" > "${state_dir}/uid"
install -m 700 "$(readlink -f "$0")" "${worker}"
cat > "/etc/systemd/system/${unit}" <<'EOF'
[Unit]
Description=Rename Jetson nvidia account to syncrobotic before user sessions
DefaultDependencies=no
After=local-fs.target
Before=sysinit.target systemd-user-sessions.service display-manager.service ssh.service
RequiresMountsFor=/home /var /usr/local/sbin
ConditionPathExists=!/var/lib/syr-account-rename/complete

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/syr-account-rename --apply
RemainAfterExit=yes
UMask=0077

[Install]
WantedBy=sysinit.target
EOF
chmod 644 "/etc/systemd/system/${unit}"
systemctl daemon-reload
systemctl enable "${unit}"
echo "Scheduled. Reboot with: sudo reboot"
echo "After reboot, log in with username syncrobotic and password syncrobotic."
echo "If the change fails, check: sudo journalctl -b -u ${unit}"
