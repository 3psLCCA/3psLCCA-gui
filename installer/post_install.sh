#!/usr/bin/env bash

set -e

APP_NAME="3psLCCA"      # shortcut name, same as the Windows installer
EXE_NAME="threePSLCCA"  # the conda package and launcher keep this name
INSTALL_DIR="$PREFIX"

# Run as root (sudo, installed to /opt/threePSLCCA for all users): the shortcut
# goes to the system menu so every user sees it; root's own home is the wrong
# place. That install gets no uninstall shortcut, since only root can remove it.
# The uninstaller reads ALL_USERS_MARKER, so both agree on the install type.
ALL_USERS_MARKER="$INSTALL_DIR/.all-users"
if [ "$(id -u)" -eq 0 ]; then
    apps_dir="/usr/share/applications"
    all_users=1
    touch "$ALL_USERS_MARKER"
else
    apps_dir="$HOME/.local/share/applications"
    all_users=0
    rm -f "$ALL_USERS_MARKER"   # left by an earlier all-users install here
fi
launch_shortcut="$apps_dir/$APP_NAME.desktop"
uninstall_shortcut="$apps_dir/Uninstall-$APP_NAME.desktop"
ICON_FILE="$INSTALL_DIR/logo-3psLCCA.png"
LAUNCHER="$INSTALL_DIR/bin/$EXE_NAME"
UNINSTALLER="$INSTALL_DIR/Uninstall-lcca-gui.sh"
[ -f "$LAUNCHER" ] || echo "Launcher not found: $LAUNCHER"
[ -f "$UNINSTALLER" ] || echo "Uninstaller not found: $UNINSTALLER"

echo "Creating application launcher..."

mkdir -p "$apps_dir"
# shortcuts of older versions, named after the exe
rm -f "$apps_dir/$EXE_NAME.desktop" "$apps_dir/Uninstall-$EXE_NAME.desktop"

cat <<EOF > "$launch_shortcut"
[Desktop Entry]
Name=$APP_NAME
Exec="$LAUNCHER"
Icon=$ICON_FILE
Type=Application
Categories=Science;Education;
Terminal=false
EOF

# explicit modes: root's umask may be 077, which would hide the shortcut
chmod 755 "$launch_shortcut"

echo "Launcher created at:"
echo "$launch_shortcut"

echo "Creating application Uninstaller..."
if [ -f "$UNINSTALLER" ]; then
    chmod 755 "$UNINSTALLER"
fi
if [ "$all_users" -eq 1 ]; then
    echo "Installed for all users: uninstall with  sudo \"$UNINSTALLER\""
elif [ -f "$UNINSTALLER" ]; then

    cat <<EOF > "$uninstall_shortcut"
[Desktop Entry]
Name=Uninstall $APP_NAME
Exec="$UNINSTALLER"
Icon=$ICON_FILE
Type=Application
Categories=Science;Education;
Terminal=true
EOF

    chmod 755 "$uninstall_shortcut"

    echo "Uninstaller created at:"
    echo "$uninstall_shortcut"
fi

update-desktop-database "$apps_dir" 2>/dev/null || true
