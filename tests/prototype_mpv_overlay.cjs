/**
 * Prototipo isolato Fix 4c — Verifica empirica su Windows + Electron + mpv.exe reale:
 * 1) Finestra figlia Win32 WS_CHILD|WS_DISABLED con mpv.exe --wid=<child_hwnd>
 * 2) BrowserWindow overlay trasparente (parent: mainWindow, transparent: true, frame: false, focusable: false)
 * 3) Verifica Z-order (overlay sopra HWND di MPV), focus (mainWindow non perde mai il focus su click overlay),
 *    click-through quando nascosto (WindowFromPoint cade su mainWindow), allineamento bounds con chat aperta/chiusa,
 *    e ZERO variazioni di GetWindowRect sull'HWND di MPV durante show/hide/mouse-move.
 */
const { app, BrowserWindow, ipcMain, screen } = require('electron');
const { spawnSync, spawn } = require('child_process');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const MPV_BIN = path.join(ROOT, 'vendor', 'mpv', 'mpv.exe');

function pyWin32(code) {
  const r = spawnSync('py', ['-3.12', '-c', code], { encoding: 'utf-8' });
  if (r.status !== 0) {
    throw new Error(`Python Win32 helper failed: ${r.stderr || r.stdout}`);
  }
  return JSON.parse(r.stdout.trim());
}

function readHwnd(win) {
  const buf = win.getNativeWindowHandle();
  return buf.length >= 8 ? Number(buf.readBigUInt64LE(0)) : buf.readUInt32LE(0);
}

app.whenReady().then(async () => {
  const results = {};
  let mpvProc = null;
  let childHostProc = null;

  try {
    const disp = screen.getPrimaryDisplay();
    results.displayScaleFactor = disp.scaleFactor;

    const mainWin = new BrowserWindow({
      x: 80,
      y: 80,
      width: 960,
      height: 540,
      frame: false,
      show: true,
      backgroundColor: '#111111',
      webPreferences: { contextIsolation: true },
    });
    await mainWin.loadURL(
      'data:text/html;charset=utf-8,' +
        encodeURIComponent(`<!doctype html><html><body style="margin:0;background:#111;color:#fff;">
          <div id="videoPane" style="position:fixed;inset:0;right:0;background:#18181b;"></div>
          <script>
            window.clicks = 0;
            document.getElementById('videoPane').addEventListener('mousedown', () => { window.clicks++; });
          </script>
        </body></html>`)
    );
    mainWin.focus();
    const mainHwnd = readHwnd(mainWin);

    // Crea finestra WS_CHILD|WS_DISABLED dentro mainHwnd e lancia mpv.exe reale dentro di essa
    childHostProc = spawn('py', [
      '-3.12',
      '-c',
      `
import ctypes, sys, time, json
from ctypes import wintypes
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
parent = int(sys.argv[1])
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_DISABLED = 0x08000000
WS_CLIPSIBLINGS = 0x04000000
WS_CLIPCHILDREN = 0x02000000
user32.CreateWindowExW.restype = wintypes.HWND
hwnd = user32.CreateWindowExW(0, "STATIC", "ScenaProtoMpv", WS_CHILD | WS_VISIBLE | WS_DISABLED | WS_CLIPSIBLINGS | WS_CLIPCHILDREN, 0, 0, 960, 540, wintypes.HWND(parent), None, kernel32.GetModuleHandleW(None), None)
print(json.dumps({"child_hwnd": int(hwnd)}), flush=True)
msg = wintypes.MSG()
while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
    user32.TranslateMessage(ctypes.byref(msg))
    user32.DispatchMessageW(ctypes.byref(msg))
      `,
      String(mainHwnd),
    ]);

    const childLine = await new Promise((resolve, reject) => {
      childHostProc.stdout.once('data', (d) => resolve(d.toString().trim()));
      childHostProc.once('error', reject);
    });
    const childHwnd = JSON.parse(childLine).child_hwnd;
    results.childHwndCreated = childHwnd > 0;

    mpvProc = spawn(MPV_BIN, [
      `--wid=${childHwnd}`,
      '--no-config',
      '--vo=gpu',
      '--force-window=immediate',
      '--idle=yes',
      '--osc=no',
      '--no-border',
    ]);
    await new Promise((r) => setTimeout(r, 700));

    // Crea BrowserWindow overlay trasparente owned da mainWin
    let overlayClicks = 0;
    ipcMain.on('proto:overlay-click', () => {
      overlayClicks += 1;
    });

    const overlayWin = new BrowserWindow({
      parent: mainWin,
      x: 80,
      y: 80 + 540 - 84,
      width: 960,
      height: 84,
      frame: false,
      transparent: true,
      resizable: false,
      movable: false,
      minimizable: false,
      maximizable: false,
      closable: false,
      focusable: false,
      skipTaskbar: true,
      hasShadow: false,
      show: false,
      backgroundColor: '#00000000',
      webPreferences: {
        nodeIntegration: true,
        contextIsolation: false,
      },
    });
    await overlayWin.loadURL(
      'data:text/html;charset=utf-8,' +
        encodeURIComponent(`<!doctype html><html><body style="margin:0;background:transparent;overflow:hidden;">
          <div id="bar" onclick="require('electron').ipcRenderer.send('proto:overlay-click')"
               style="height:84px;display:flex;align-items:center;padding:0 20px;background:rgba(12,12,16,0.88);color:#fff;font-family:sans-serif;">
            CONTROLLI OVERLAY LIVE
          </div>
        </body></html>`)
    );
    const fgBefore = pyWin32(`import ctypes, json; print(json.dumps({"fg": int(ctypes.windll.user32.GetForegroundWindow())}))`).fg;
    overlayWin.showInactive();
    const overlayHwnd = readHwnd(overlayWin);
    await new Promise((r) => setTimeout(r, 550));

    // 1) Misura rect iniziale di MPV HWND e Z-order/Hit-test quando overlay è VISIBILE
    const checkVisible = pyWin32(`
import ctypes, json
from ctypes import wintypes
u = ctypes.windll.user32
class RECT(ctypes.Structure):
    _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]
class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
rm = RECT(); u.GetWindowRect(wintypes.HWND(${childHwnd}), ctypes.byref(rm))
ro = RECT(); u.GetWindowRect(wintypes.HWND(${overlayHwnd}), ctypes.byref(ro))
cx = (ro.l + ro.r) // 2
cy = (ro.t + ro.b) // 2
hit = u.WindowFromPoint(POINT(cx, cy))
root_hit = u.GetAncestor(wintypes.HWND(hit), 2) # GA_ROOT
order = []
cur = u.GetTopWindow(None)
while cur:
    if cur in (${overlayHwnd}, ${mainHwnd}):
        order.append(int(cur))
    cur = u.GetWindow(cur, 2)
fg = u.GetForegroundWindow()
print(json.dumps({
    "mpv_rect": [rm.l, rm.t, rm.r, rm.b],
    "overlay_rect": [ro.l, ro.t, ro.r, ro.b],
    "hit_hwnd": int(hit),
    "root_hit": int(root_hit),
    "z_order": order,
    "foreground_hwnd": int(fg),
}))
`);
    results.zOrderOverlayAboveMain =
      checkVisible.z_order.indexOf(overlayHwnd) !== -1 &&
      checkVisible.z_order.indexOf(overlayHwnd) < checkVisible.z_order.indexOf(mainHwnd);
    results.visibleHitTargetsOverlay = checkVisible.root_hit === overlayHwnd;
    results.showInactivePreservesFocus = checkVisible.foreground_hwnd === fgBefore && checkVisible.foreground_hwnd !== overlayHwnd;

    // 2) Fade-out + click-through quando invisibile (setIgnoreMouseEvents(true, { forward: true }))
    overlayWin.setIgnoreMouseEvents(true, { forward: true });
    overlayWin.setOpacity(0.0);
    await new Promise((r) => setTimeout(r, 150));

    const checkHidden = pyWin32(`
import ctypes, json
from ctypes import wintypes
u = ctypes.windll.user32
class RECT(ctypes.Structure):
    _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]
class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
rm = RECT(); u.GetWindowRect(wintypes.HWND(${childHwnd}), ctypes.byref(rm))
ro = RECT(); u.GetWindowRect(wintypes.HWND(${overlayHwnd}), ctypes.byref(ro))
cx = (ro.l + ro.r) // 2
cy = (ro.t + ro.b) // 2
hit = u.WindowFromPoint(POINT(cx, cy))
root_hit = u.GetAncestor(wintypes.HWND(hit), 2) # GA_ROOT
print(json.dumps({
    "mpv_rect_after_hide": [rm.l, rm.t, rm.r, rm.b],
    "hit_hwnd_when_hidden": int(hit),
    "root_hit_when_hidden": int(root_hit),
}))
`);
    results.clickThroughPassesToMain = checkHidden.root_hit_when_hidden === mainHwnd && checkHidden.hit_hwnd_when_hidden !== overlayHwnd;
    results.zeroMpvShiftOrResizeOnToggle =
      JSON.stringify(checkVisible.mpv_rect) === JSON.stringify(checkHidden.mpv_rect_after_hide);

    // 3) Simula apertura Chat (larghezza area video da 960 a 620, -340px chat): overlay si restringe esattamente a 620px senza coprire la chat
    overlayWin.setIgnoreMouseEvents(false);
    overlayWin.setOpacity(1.0);
    const mainBounds = mainWin.getContentBounds();
    overlayWin.setBounds({
      x: mainBounds.x,
      y: mainBounds.y + mainBounds.height - 84,
      width: mainBounds.width - 340,
      height: 84,
    });
    await new Promise((r) => setTimeout(r, 120));
    const obChat = overlayWin.getBounds();
    results.chatOpenWidthAligned = obChat.width === 620 && obChat.x === mainBounds.x;

    console.log('PROTOTYPE_RESULT:' + JSON.stringify(results));
  } catch (err) {
    console.error('PROTOTYPE_ERROR:', err);
    process.exitCode = 1;
  } finally {
    if (mpvProc) try { mpvProc.kill(); } catch (_) {}
    if (childHostProc) try { childHostProc.kill(); } catch (_) {}
    app.quit();
  }
});
