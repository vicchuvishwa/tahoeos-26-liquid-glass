#!/bin/sh
# Session-scoped environment variables (loaded by Plasma BEFORE kwin_wayland starts, NOT SDDM!)
# Keeping QT_QPA_PLATFORMTHEME out of /etc/environment preserves the v4 SDDM fix.
export QT_QPA_PLATFORMTHEME=kde
export GTK_USE_PORTAL=1
export KDE_NO_GLOBAL_MENU=0
export XCURSOR_THEME=MacTahoe-cursors
export XCURSOR_SIZE=24

# Seed kglobalshortcutsrc BEFORE kwin_wayland initializes embedded kglobalaccel so
# Alt+Space launches Spotlight (NOT KRunner) on the very first live session.
SHORTCUTS_FILE="${HOME}/.config/kglobalshortcutsrc"
if [ -n "${HOME:-}" ] && { [ ! -f "${SHORTCUTS_FILE}" ] || ! grep -q 'tahoe-spotlight.desktop' "${SHORTCUTS_FILE}" 2>/dev/null; }; then
  mkdir -p "${HOME}/.config"
  cat > "${SHORTCUTS_FILE}" <<'EOF'
[krunner.desktop]
_k_friendly_name=KRunner
_launch=Alt+F2,Alt+F2,KRunner

[org.kde.krunner.desktop]
_k_friendly_name=KRunner
_launch=Alt+F2,Alt+F2,KRunner

[services][org.kde.krunner.desktop]
_launch=Alt+F2,Alt+F2,KRunner

[services][tahoe-spotlight.desktop]
_launch=Alt+Space,Alt+Space,Spotlight Search

[tahoe-spotlight.desktop]
_k_friendly_name=Spotlight Search
_launch=Alt+Space,none,Spotlight Search

[services][tahoe-control-center.desktop]
_launch=Meta+Shift+C,Meta+Shift+C,Control Center

[tahoe-control-center.desktop]
_k_friendly_name=Control Center
_launch=Meta+Shift+C,none,Control Center

[services][tahoe-live-activity.desktop]
_launch=Meta+Shift+L,Meta+Shift+L,Live Activities

[tahoe-live-activity.desktop]
_k_friendly_name=Live Activities
_launch=Meta+Shift+L,none,Live Activities

[services][tahoe-game-overlay.desktop]
_launch=Meta+G,Meta+G,Game Overlay

[tahoe-game-overlay.desktop]
_k_friendly_name=Game Overlay
_launch=Meta+G,none,Game Overlay
EOF
fi

# VirtualBox 7.2 / VM hypervisor stability & smoothness guardrails
if command -v systemd-detect-virt >/dev/null 2>&1; then
  VIRT="$(systemd-detect-virt 2>/dev/null || echo none)"
  case "${VIRT}" in
    oracle|vmware|qemu|kvm|virtualbox|bochs|microsoft|xen)
      # Proven v4/v5/v6.1 VirtualBox VMSVGA black-screen & disappearing-cursor fixes
      export KWIN_FORCE_SW_CURSOR=1
      export KWIN_DRM_NO_AMS=1
      export KWIN_DRM_USE_MODIFIERS=0
      export KWIN_DRM_NO_DIRECT_SCANOUT=1
      export WLR_NO_HARDWARE_CURSORS=1
      # Avoid VRR stalls on virtualized displays
      export KWIN_NO_VRR=1

      # Do NOT unconditionally force LIBGL_ALWAYS_SOFTWARE=1 when 3D acceleration
      # provides a working DRI render node (keeps VMSVGA 3D fast and smooth!).
      if [ "${TAHOE_FORCE_SW_RENDER:-0}" = "1" ]; then
        export LIBGL_ALWAYS_SOFTWARE=1
        export QSG_RENDER_LOOP=basic
      elif ! ls /dev/dri/renderD* >/dev/null 2>&1; then
        # No 3D render node (2D fallback): use single-threaded Qt scene graph loop
        # to prevent threaded swap deadlocks/stutters on software Mesa.
        export QSG_RENDER_LOOP=basic
      fi
      ;;
  esac
fi
