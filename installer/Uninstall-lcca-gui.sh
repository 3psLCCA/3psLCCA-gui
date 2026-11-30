#!/usr/bin/env bash

APP_NAME="3psLCCA"      # shortcut name, same as the Windows installer
EXE_NAME="threePSLCCA"  # shortcuts of older versions had this name
PREFIX="$( cd "$( dirname "$(readlink -f "$0")" )" && pwd )"

# post_install.sh leaves .all-users in an install for all users (/opt/threePSLCCA):
# only root can remove it, and its shortcut is in the system menu.
if [ -f "$PREFIX/.all-users" ] || [ ! -w "$PREFIX" ]; then
    if [ "$(id -u)" -ne 0 ]; then
        echo "3psLCCA is installed for all users. Uninstall it with:"
        echo "  sudo \"$PREFIX/Uninstall-lcca-gui.sh\""
        read -p "Press Enter to close this window..."
        exit 1
    fi
    apps_dir="/usr/share/applications"
    user_home="$HOME"
else
    # an install for one user, also when run with sudo: that user's shortcuts
    user_home="$HOME"
    if [ "$(id -u)" -eq 0 ] && [ -n "$SUDO_USER" ]; then
        user_home="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
        [ -n "$user_home" ] || user_home="$HOME"
    fi
    apps_dir="$user_home/.local/share/applications"
fi

read -p "Are you sure you want to uninstall 3psLCCA? [y/N]: " confirm
[[ "$confirm" == "y" || "$confirm" == "Y" ]] || exit 0

echo "Removing 3psLCCA shortcuts..."

rm -f "$apps_dir/$APP_NAME.desktop" 2>/dev/null
rm -f "$user_home/Desktop/$APP_NAME.desktop"  2>/dev/null
rm -f "$apps_dir/Uninstall-$APP_NAME.desktop" 2>/dev/null
rm -f "$apps_dir/$EXE_NAME.desktop" 2>/dev/null
rm -f "$user_home/Desktop/$EXE_NAME.desktop" 2>/dev/null
rm -f "$apps_dir/Uninstall-$EXE_NAME.desktop" 2>/dev/null


update-desktop-database "$apps_dir" 2>/dev/null || true

# only remove a real install folder (it has conda-meta), never "/" or a folder
# this script was copied to
if [ -n "$PREFIX" ] && [ "$PREFIX" != "/" ] && [ -d "$PREFIX/conda-meta" ]; then
    rm -rf "$PREFIX"
fi

echo "3psLCCA cleanup complete."
read -p "Press Enter to close this window..."
