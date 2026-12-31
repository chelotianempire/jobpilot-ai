"""Push notifications: in-app activity (always) + Windows toast (best effort).
The in-app notification carries a Review target view; the browser shows a
system Notification too while the app is open. Windows toasts use PowerShell
WinRT and fail silently — the in-app record is the source of truth."""
import subprocess, sys
from pathlib import Path

from . import db

_windows_tried = False

def _brand_avatar_uri():
    """JobPilot AI avatar (static/jobpilot-avatar.png) as a file URI for toasts."""
    try:
        mei = getattr(sys, "_MEIPASS", None)
        base = Path(mei) if mei else Path(__file__).resolve().parent.parent
        f = base / "static" / "jobpilot-avatar.png"
        return f.resolve().as_uri() if f.exists() else ""
    except Exception:
        return ""

def _toast_windows(title, body):
    global _windows_tried
    if sys.platform != "win32": return False
    # Notifications carry the user's profile picture when set,
    # falling back to the JobPilot AI avatar.
    avatar_uri = ""
    try:
        from . import account as _acct
        if db.active_profile_id() == "main":  # account avatar is main's; other consoles use the brand mark
            f = _acct.avatar_file()
            if f: avatar_uri = f.resolve().as_uri()
    except Exception:
        pass
    if not avatar_uri: avatar_uri = _brand_avatar_uri()
    script = r'''
$ErrorActionPreference = "SilentlyContinue"
$title = $env:JP_TITLE; $body = $env:JP_BODY; $avatar = $env:JP_AVATAR
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
if ($avatar) {
  $template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastImageAndText02)
  $imgs = $template.GetElementsByTagName("image")
  $imgs.Item(0).SetAttribute("src", $avatar)
} else {
  $template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
}
$nodes = $template.GetElementsByTagName("text")
$nodes.Item(0).AppendChild($template.CreateTextNode($title)) > $null
$nodes.Item(1).AppendChild($template.CreateTextNode($body)) > $null
$toast = [Windows.UI.Notifications.ToastNotification]::new($template)
$manager = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("JobPilot AI")
$manager.Show($toast)
'''
    try:
        import os
        env = dict(os.environ); env["JP_TITLE"] = title[:80]; env["JP_BODY"] = body[:160]; env["JP_AVATAR"] = avatar_uri
        # CREATE_NO_WINDOW: toast helpers must never flash a console/PowerShell window
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                           capture_output=True, timeout=15, env=env,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)
        return r.returncode == 0
    except Exception:
        return False

def push(kind, title, detail="", view=""):
    """Record activity + optional OS toast. Returns the activity row id."""
    settings = db.get_settings()
    db.log_activity(kind, title, detail)
    row = db.row("SELECT id FROM activity ORDER BY created_at DESC, rowid DESC LIMIT 1")
    if (settings.get("notifications") or "true") == "true":
        _toast_windows(title, detail)
    return row["id"] if row else ""
