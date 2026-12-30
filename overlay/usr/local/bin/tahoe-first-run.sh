#!/usr/bin/env bash
set -euo pipefail

FORCE=0
if [[ "${1:-}" == "--force" ]]; then
  FORCE=1
fi

STAMP="${HOME}/.config/.tahoe-26-v7.1-liquid-glass-initialized"
if [[ "${FORCE}" -eq 0 && -f "${STAMP}" ]]; then
  exit 0
fi

QDBUS="$(command -v qdbus6 || command -v qdbus || true)"
if [[ -z "${QDBUS}" ]]; then
  exit 0
fi

# Wait cleanly for PlasmaShell and KWin D-Bus readiness (0.5s polling, max ~30s)
for _ in $(seq 1 60); do
  if "${QDBUS}" org.kde.plasmashell /PlasmaShell >/dev/null 2>&1 && \
     "${QDBUS}" org.kde.KWin /KWin >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

# Ensure Downloads stack directory exists for bottom dock
mkdir -p "${HOME}/Downloads" "${HOME}/.config/tahoe"

# Detect VM / software render state via tahoe-perf-tune (or inline fallback)
TAHOE_IS_VM=0
TAHOE_SW_RENDER=0
TAHOE_PROFILE="smooth"
if [[ -x /usr/local/bin/tahoe-perf-tune ]]; then
  # shellcheck disable=SC1090
  eval "$(/usr/local/bin/tahoe-perf-tune --probe 2>/dev/null || true)"
else
  VIRT_TYPE="$(systemd-detect-virt 2>/dev/null || echo none)"
  case "${VIRT_TYPE}" in
    oracle|vmware|qemu|kvm|virtualbox|bochs|microsoft|xen) TAHOE_IS_VM=1 ;;
  esac
  if ! ls /dev/dri/renderD* >/dev/null 2>&1; then
    TAHOE_SW_RENDER=1
  fi
  if [[ "${TAHOE_IS_VM}" -eq 1 || "${TAHOE_SW_RENDER}" -eq 1 ]]; then
    TAHOE_PROFILE="smooth"
  else
    TAHOE_PROFILE="gpu"
  fi
fi

# Read user theme preference from ~/.config/tahoe/state.json (default: "light" Azure Liquid Glass)
THEME_MODE="light"
if [[ -f "${HOME}/.config/tahoe/state.json" ]] && command -v python3 >/dev/null 2>&1; then
  PARSED_MODE="$(python3 -c '
import json, sys
try:
    with open(sys.argv[1], "r", encoding="utf-8") as f:
        d = json.load(f)
    m = str(d.get("theme") or d.get("mode") or "light").lower()
    print("dark" if m == "dark" else "light")
except Exception:
    print("light")
' "${HOME}/.config/tahoe/state.json" 2>/dev/null || echo light)"
  THEME_MODE="${PARSED_MODE}"
fi

# Select optimal wallpaper asset (1080p fast VM texture on VMs, 4K on bare-metal)
pick_wallpaper() {
  local mode="$1" is_vm="$2" cand
  local -a candidates
  if [[ "${mode}" == "dark" ]]; then
    if [[ "${is_vm}" -eq 1 ]]; then
      candidates=(
        "/usr/share/tahoe-assets/tahoe-26-dark-wave-1080p.png"
        "/usr/share/tahoe-assets/tahoe-26-dark-wave.png"
        "/usr/share/wallpapers/MacTahoe-Dark/contents/images/3840x2160.jpeg"
      )
    else
      candidates=(
        "/usr/share/tahoe-assets/tahoe-26-dark-wave.png"
        "/usr/share/tahoe-assets/tahoe-26-dark-wave-1080p.png"
        "/usr/share/wallpapers/MacTahoe-Dark/contents/images/3840x2160.jpeg"
      )
    fi
  else
    if [[ "${is_vm}" -eq 1 ]]; then
      candidates=(
        "/usr/share/tahoe-assets/tahoe-26-light-wave-1080p.png"
        "/usr/share/tahoe-assets/tahoe-26-light-wave.png"
        "/usr/share/wallpapers/MacTahoe-Light/contents/images/3840x2160.jpeg"
      )
    else
      candidates=(
        "/usr/share/tahoe-assets/tahoe-26-light-wave.png"
        "/usr/share/tahoe-assets/tahoe-26-light-wave-1080p.png"
        "/usr/share/wallpapers/MacTahoe-Light/contents/images/3840x2160.jpeg"
      )
    fi
  fi
  for cand in "${candidates[@]}"; do
    if [[ -f "${cand}" ]]; then
      echo "${cand}"
      return 0
    fi
  done
  echo ""
}

WALLPAPER_PATH="$(pick_wallpaper "${THEME_MODE}" "${TAHOE_IS_VM}")"

# Choose top menu bar emblem & right-side icons matched to theme contrast
if [[ "${THEME_MODE}" == "dark" ]]; then
  MENU_ICON="/usr/share/tahoe-assets/tahoe-menu-emblem.svg"
  ICON_LIVE="/usr/share/tahoe-assets/icons/topbar-live-activity.svg"
  ICON_SPOT="/usr/share/tahoe-assets/icons/topbar-spotlight.svg"
  ICON_CC="/usr/share/tahoe-assets/icons/topbar-control-center.svg"
else
  MENU_ICON="/usr/share/tahoe-assets/tahoe-menu-emblem-dark.svg"
  ICON_LIVE="/usr/share/tahoe-assets/icons/topbar-live-activity-dark.svg"
  ICON_SPOT="/usr/share/tahoe-assets/icons/topbar-spotlight-dark.svg"
  ICON_CC="/usr/share/tahoe-assets/icons/topbar-control-center-dark.svg"
fi
[[ -f "${MENU_ICON}" ]] || MENU_ICON="start-here"
[[ -f "${ICON_LIVE}" ]] || ICON_LIVE="clock"
[[ -f "${ICON_SPOT}" ]] || ICON_SPOT="edit-find"
[[ -f "${ICON_CC}" ]] || ICON_CC="preferences-system"

# Apply theme defaults (Light Azure Liquid Glass default matching reference Image 2)
if command -v kwriteconfig6 >/dev/null 2>&1; then
  if [[ "${THEME_MODE}" == "dark" ]]; then
    kwriteconfig6 --file kdeglobals --group General --key ColorScheme "MacTahoeDark"
    kwriteconfig6 --file kdeglobals --group Icons --key Theme "MacTahoe-dark"
    kwriteconfig6 --file kdeglobals --group KDE --key LookAndFeelPackage "com.github.vinceliuice.MacTahoe-Dark"
    kwriteconfig6 --file kdeglobals --group KDE --key widgetStyle "kvantum-dark"
    kwriteconfig6 --file plasmarc --group Theme --key name "MacTahoe-Dark"
    kwriteconfig6 --file konsolerc --group "Desktop Entry" --key DefaultProfile "TahoeDark.profile"
    kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key theme "__aurorae__svg__MacTahoe-Dark"
  else
    kwriteconfig6 --file kdeglobals --group General --key ColorScheme "MacTahoeLight"
    kwriteconfig6 --file kdeglobals --group Icons --key Theme "MacTahoe"
    kwriteconfig6 --file kdeglobals --group KDE --key LookAndFeelPackage "com.github.vinceliuice.MacTahoe-Light"
    kwriteconfig6 --file kdeglobals --group KDE --key widgetStyle "kvantum"
    kwriteconfig6 --file plasmarc --group Theme --key name "MacTahoe-Light"
    kwriteconfig6 --file konsolerc --group "Desktop Entry" --key DefaultProfile "TahoeLight.profile"
    kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key theme "__aurorae__svg__MacTahoe-Light"
  fi

  kwriteconfig6 --file plasmarc --group AdaptiveTransparency --key enabled "true"
  kwriteconfig6 --file kdeglobals --group General --key font "Inter,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
  kwriteconfig6 --file kdeglobals --group General --key fixed "JetBrainsMono Nerd Font,11,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
  kwriteconfig6 --file kdeglobals --group General --key menuFont "Inter,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
  kwriteconfig6 --file kdeglobals --group General --key toolBarFont "Inter,9,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
  kwriteconfig6 --file kdeglobals --group WM --key activeFont "Inter,10,-1,5,600,0,0,0,0,0,0,0,0,0,0,1"
  kwriteconfig6 --file kdeglobals --group KDE --key AnimationDurationFactor "0.45"
  kwriteconfig6 --file kcminputrc --group Mouse --key cursorTheme "${XCURSOR_THEME:-MacTahoe-cursors}"
  kwriteconfig6 --file kcminputrc --group Mouse --key cursorSize "24"
  kwriteconfig6 --file kwinrc --group Plugins --key hidecursorEnabled "false"
  kwriteconfig6 --file kwinrc --group Plugins --key shakecursorEnabled "false"

  # Native KWin window rules so Tahoe Widgets/CC/Spotlight never appear in Dock
  # and Widgets always anchor cleanly at (16,40) even under pure Wayland (no XWayland)!
  kwriteconfig6 --file kwinrulesrc --group "General" --key "count" "3"
  kwriteconfig6 --file kwinrulesrc --group "General" --key "rules" "1,2,3"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "Description" "Tahoe Widgets"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "title" "Tahoe Widgets"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "titlematch" "1"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "position" "16,40"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "positionrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "skiptaskbar" "true"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "skiptaskbarrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "skippager" "true"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "skippagerrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "skipswitcher" "true"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "skipswitcherrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "below" "true"
  kwriteconfig6 --file kwinrulesrc --group "1" --key "belowrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "Description" "Tahoe Control Center"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "title" "Tahoe Control Center"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "titlematch" "1"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "skiptaskbar" "true"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "skiptaskbarrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "skippager" "true"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "skippagerrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "skipswitcher" "true"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "skipswitcherrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "above" "true"
  kwriteconfig6 --file kwinrulesrc --group "2" --key "aboverule" "2"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "Description" "Tahoe Spotlight"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "title" "Spotlight Search"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "titlematch" "1"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "skiptaskbar" "true"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "skiptaskbarrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "skippager" "true"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "skippagerrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "skipswitcher" "true"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "skipswitcherrule" "2"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "above" "true"
  kwriteconfig6 --file kwinrulesrc --group "3" --key "aboverule" "2"

  # Gently wake lazy XWayland once so XCB overlays (tahoe-widgets/CC/Spotlight) connect immediately
  if [[ -n "${DISPLAY:-}" ]] && command -v xrandr >/dev/null 2>&1; then
    timeout 3 xrandr --current >/dev/null 2>&1 || true
  fi
  kwriteconfig6 --file krunnerrc --group General --key FreeFloating "true"
  kwriteconfig6 --file baloofilerc --group "Basic Settings" --key "Indexing-Enabled" "false"

  # KWin MacTahoe titlebars + left traffic-light buttons
  kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key ButtonsOnLeft "XIA"
  kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key ButtonsOnRight ""
  kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key BorderSize "None"
  kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key BorderSizeAuto "false"
  kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key library "org.kde.kwin.aurorae"

  # Free Alt+Space from KRunner so Spotlight owns Alt+Space exclusively (KRunner stays on Alt+F2)
  kwriteconfig6 --file kglobalshortcutsrc --group "services" --group "org.kde.krunner.desktop" --key "_launch" "Alt+F2,Alt+F2,KRunner"
  kwriteconfig6 --file kglobalshortcutsrc --group "org.kde.krunner.desktop" --key "_launch" "Alt+F2,Alt+F2,KRunner"
  kwriteconfig6 --file kglobalshortcutsrc --group "krunner.desktop" --key "_launch" "Alt+F2,Alt+F2,KRunner"

  # Register global shortcuts for Spotlight, Control Center, Live Activities & Game Overlay
  kwriteconfig6 --file kglobalshortcutsrc --group "services" --group "tahoe-spotlight.desktop" --key "_launch" "Alt+Space,Alt+Space,Spotlight Search"
  kwriteconfig6 --file kglobalshortcutsrc --group "tahoe-spotlight.desktop" --key "_launch" "Alt+Space,none,Spotlight Search"
  kwriteconfig6 --file kglobalshortcutsrc --group "services" --group "tahoe-control-center.desktop" --key "_launch" "Meta+Shift+C,Meta+Shift+C,Control Center"
  kwriteconfig6 --file kglobalshortcutsrc --group "tahoe-control-center.desktop" --key "_launch" "Meta+Shift+C,none,Control Center"
  if [[ -f /usr/share/applications/tahoe-live-activity.desktop ]]; then
    kwriteconfig6 --file kglobalshortcutsrc --group "services" --group "tahoe-live-activity.desktop" --key "_launch" "Meta+Shift+L,Meta+Shift+L,Live Activities"
    kwriteconfig6 --file kglobalshortcutsrc --group "tahoe-live-activity.desktop" --key "_launch" "Meta+Shift+L,none,Live Activities"
  fi
  if [[ -f /usr/share/applications/tahoe-game-overlay.desktop ]]; then
    kwriteconfig6 --file kglobalshortcutsrc --group "services" --group "tahoe-game-overlay.desktop" --key "_launch" "Meta+G,Meta+G,Game Overlay"
    kwriteconfig6 --file kglobalshortcutsrc --group "tahoe-game-overlay.desktop" --key "_launch" "Meta+G,none,Game Overlay"
  fi

  # Also unregister KRunner's live global shortcut in embedded kglobalaccel so
  # Alt+Space opens Spotlight on the VERY first live session without logout.
  "${QDBUS}" org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel.unregister "org.kde.krunner.desktop" "_launch" >/dev/null 2>&1 || true
  "${QDBUS}" org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel.unregister "krunner.desktop" "_launch" >/dev/null 2>&1 || true
  if command -v systemctl >/dev/null 2>&1; then
    systemctl --user restart plasma-kglobalaccel.service >/dev/null 2>&1 || true
  fi
fi

# Run session VM tuning (disables baloo, ensures VBoxClient clipboard/auto-resize,
# applies safe VirtualBox KWin blur+contrast OR bare-metal Better Blur DX)
if [[ -x /usr/local/bin/tahoe-perf-tune ]]; then
  /usr/local/bin/tahoe-perf-tune --session || true
elif command -v kwriteconfig6 >/dev/null 2>&1; then
  kwriteconfig6 --file kwinrc --group Compositing --key LatencyPolicy "Medium"
  kwriteconfig6 --file kwinrc --group Compositing --key WindowsBlockCompositing "true"
  kwriteconfig6 --file kwinrc --group Plugins --key better_blur_dxEnabled "false"
  kwriteconfig6 --file kwinrc --group Plugins --key kwin4_effect_shapecornersEnabled "false"
  kwriteconfig6 --file kwinrc --group Plugins --key blurEnabled "true"
  kwriteconfig6 --file kwinrc --group Plugins --key contrastEnabled "true"
  kwriteconfig6 --file kwinrc --group Effect-blur --key BlurStrength "7"
  kwriteconfig6 --file kwinrc --group Effect-blur --key NoiseStrength "0"
fi

# Build filtered list of existing dock launchers in reference Image 2 order
DOCK_CANDIDATES=(
  "org.kde.dolphin.desktop"
  "firefox.desktop"
  "org.kde.gwenview.desktop"
  "org.kde.kclock.desktop"
  "org.kde.kate.desktop"
  "org.kde.elisa.desktop"
  "org.kde.haruna.desktop"
  "org.kde.kweather.desktop"
  "tahoe-journal.desktop"
  "tahoe-shortcuts.desktop"
  "org.kde.kcalc.desktop"
  "org.kde.konsole.desktop"
  "systemsettings.desktop"
  "tahoe-about.desktop"
)

DOCK_LAUNCHERS_JS=""
for app in "${DOCK_CANDIDATES[@]}"; do
  if [[ -f "/usr/share/applications/${app}" || -f "${HOME}/.local/share/applications/${app}" ]]; then
    if [[ -n "${DOCK_LAUNCHERS_JS}" ]]; then
      DOCK_LAUNCHERS_JS+=", "
    fi
    DOCK_LAUNCHERS_JS+="\"applications:${app}\""
  fi
done

# Optional top-bar desktop entries (only add widgets whose .desktop file exists)
HAS_LIVE_ACTIVITY="false"
[[ -f /usr/share/applications/tahoe-live-activity.desktop ]] && HAS_LIVE_ACTIVITY="true"
HAS_SPOTLIGHT="false"
[[ -f /usr/share/applications/tahoe-spotlight.desktop ]] && HAS_SPOTLIGHT="true"
HAS_CC="false"
[[ -f /usr/share/applications/tahoe-control-center.desktop ]] && HAS_CC="true"

WALLPAPER_URI=""
if [[ -n "${WALLPAPER_PATH}" ]]; then
  WALLPAPER_URI="file://${WALLPAPER_PATH}"
fi

# Escape single quotes/backslashes for safe JS embedding
js_esc() {
  printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

MENU_ICON_JS="$(js_esc "${MENU_ICON}")"
ICON_LIVE_JS="$(js_esc "${ICON_LIVE}")"
ICON_SPOT_JS="$(js_esc "${ICON_SPOT}")"
ICON_CC_JS="$(js_esc "${ICON_CC}")"
WALLPAPER_URI_JS="$(js_esc "${WALLPAPER_URI}")"
HOME_JS="$(js_esc "${HOME}")"

# Configure macOS Tahoe 26 top menu bar (~28px) + centered floating glass bottom dock + Downloads stack + Trash
PLASMA_JS=$(cat <<JS
var allPanels = panels();
for (var i = 0; i < allPanels.length; i++) {
    allPanels[i].remove();
}

// Top macOS Tahoe 26 slim crystal-clear Liquid Glass menu bar (28px)
var topBar = new Panel("org.kde.panel");
topBar.location = "top";
topBar.height = 28;
topBar.floating = false;
topBar.lengthMode = "fill";
try { topBar.opacity = "translucent"; } catch (e) {}

// Left: Tahoe menu emblem + full horizontal global menu (Finder-style File/Edit/View/Go/Window/Help)
var launcher = topBar.addWidget("org.kde.plasma.kickoff");
launcher.currentConfigGroup = ["General"];
launcher.writeConfig("icon", "${MENU_ICON_JS}");
launcher.writeConfig("favoritesPortedToKAstats", true);

var appMenu = topBar.addWidget("org.kde.plasma.appmenu");
try {
    appMenu.currentConfigGroup = ["Appearance"];
    appMenu.writeConfig("containmentDisplayLimit", 1);
    appMenu.writeConfig("compactView", false);
} catch (e) {}

topBar.addWidget("org.kde.plasma.panelspacer");

// Right: User badge, Live Activities, System Tray (Wi-Fi/Battery/Sound), Spotlight, Control Center, Clock
try {
    var userBtn = topBar.addWidget("org.kde.plasma.userswitcher");
    userBtn.currentConfigGroup = ["General"];
    userBtn.writeConfig("showFace", true);
    userBtn.writeConfig("showName", false);
    userBtn.writeConfig("showFullName", false);
    userBtn.writeConfig("showTechnicalInfo", false);
} catch (e) {}

if (${HAS_LIVE_ACTIVITY}) {
    var liveBtn = topBar.addWidget("org.kde.plasma.icon");
    liveBtn.currentConfigGroup = ["General"];
    liveBtn.writeConfig("url", "file:///usr/share/applications/tahoe-live-activity.desktop");
    liveBtn.writeConfig("localPath", "/usr/share/applications/tahoe-live-activity.desktop");
    liveBtn.writeConfig("icon", "${ICON_LIVE_JS}");
}

topBar.addWidget("org.kde.plasma.systemtray");

if (${HAS_SPOTLIGHT}) {
    var spotBtn = topBar.addWidget("org.kde.plasma.icon");
    spotBtn.currentConfigGroup = ["General"];
    spotBtn.writeConfig("url", "file:///usr/share/applications/tahoe-spotlight.desktop");
    spotBtn.writeConfig("localPath", "/usr/share/applications/tahoe-spotlight.desktop");
    spotBtn.writeConfig("icon", "${ICON_SPOT_JS}");
}

if (${HAS_CC}) {
    var ccBtn = topBar.addWidget("org.kde.plasma.icon");
    ccBtn.currentConfigGroup = ["General"];
    ccBtn.writeConfig("url", "file:///usr/share/applications/tahoe-control-center.desktop");
    ccBtn.writeConfig("localPath", "/usr/share/applications/tahoe-control-center.desktop");
    ccBtn.writeConfig("icon", "${ICON_CC_JS}");
}

// Exact Image 2 clock format: "Thu Jun 19  10:52 AM" (single-line BesideTime)
var clock = topBar.addWidget("org.kde.plasma.digitalclock");
clock.currentConfigGroup = ["Appearance"];
clock.writeConfig("showDate", true);
clock.writeConfig("dateDisplayFormat", "BesideTime");
clock.writeConfig("dateFormat", "custom");
clock.writeConfig("customDateFormat", "ddd MMM d");
clock.writeConfig("use24hFormat", 0);
clock.writeConfig("showSeconds", 0);
clock.writeConfig("boldText", false);
clock.writeConfig("autoFontAndSize", false);
clock.writeConfig("fontSize", 10);
clock.writeConfig("fontWeight", 500);
clock.writeConfig("fontFamily", "Inter");

// Bottom centered floating Liquid Glass capsule dock + Downloads stack + Trash
var scrWidth = 1280;
try {
    var geom = screenGeometry(0);
    if (geom && geom.width > 0) {
        scrWidth = geom.width;
    }
} catch (e) {}

var dock = new Panel("org.kde.panel");
dock.location = "bottom";
dock.height = (scrWidth < 1200) ? 54 : 60;
dock.floating = true;
dock.alignment = "center";
dock.lengthMode = "fit";
dock.hiding = "dodgewindows";
try { dock.opacity = "translucent"; } catch (e) {}

var tasks = dock.addWidget("org.kde.plasma.icontasks");
tasks.currentConfigGroup = ["General"];
tasks.writeConfig("launchers", [${DOCK_LAUNCHERS_JS}]);
tasks.writeConfig("showOnlyCurrentDesktop", false);
tasks.writeConfig("indicateAudioStreams", true);
tasks.writeConfig("groupingStrategy", 1);

dock.addWidget("org.kde.plasma.marginsseparator");

// Downloads stack popup (macOS dock style)
try {
    var downloads = dock.addWidget("org.kde.plasma.folder");
    downloads.currentConfigGroup = ["General"];
    downloads.writeConfig("url", "file://${HOME_JS}/Downloads");
    downloads.writeConfig("icon", "folder-download");
    downloads.writeConfig("labelMode", 0);
    downloads.writeConfig("viewMode", 0);
} catch (e) {}

dock.addWidget("org.kde.plasma.trash");

// Force Plasma 6 PanelView OpacityMode = Translucent (2) for crystal-clear Liquid Glass bar & dock
try {
    var shellCfg = ConfigFile("plasmashellrc");
    shellCfg.group = "PlasmaViews";
    var topCfg = ConfigFile(shellCfg, "Panel " + topBar.id);
    topCfg.writeEntry("panelOpacity", 2);
    var dockCfg = ConfigFile(shellCfg, "Panel " + dock.id);
    dockCfg.writeEntry("panelOpacity", 2);
} catch (e) {}

// Apply Tahoe 26 Liquid Glass blue satin wave wallpaper on every desktop
var wpUri = "${WALLPAPER_URI_JS}";
if (wpUri.length > 0) {
    var allDesktops = desktops();
    for (var d = 0; d < allDesktops.length; d++) {
        var desk = allDesktops[d];
        desk.wallpaperPlugin = "org.kde.image";
        desk.currentConfigGroup = ["Wallpaper", "org.kde.image", "General"];
        desk.writeConfig("Image", wpUri);
        desk.writeConfig("FillMode", 2);
    }
}
JS
)

"${QDBUS}" org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell.evaluateScript "${PLASMA_JS}" >/dev/null 2>&1 || true

# Apply wallpaper via Plasma CLI as belt-and-suspenders fallback
if [[ -n "${WALLPAPER_PATH}" ]] && command -v plasma-apply-wallpaperimage >/dev/null 2>&1; then
  plasma-apply-wallpaperimage "${WALLPAPER_PATH}" >/dev/null 2>&1 || true
fi

# Note: tahoe-widgets is launched once via /etc/skel/.config/autostart/tahoe-widgets.desktop
# (do NOT launch a duplicate instance here).

mkdir -p "$(dirname "${STAMP}")"
date -u +"%Y-%m-%dT%H:%M:%SZ" > "${STAMP}"
