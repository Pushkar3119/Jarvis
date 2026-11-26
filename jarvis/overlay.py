"""A click-through, non-activating window for each displayed voice target."""

import json
import sys

from .win_input import enable_dpi_awareness


def main() -> None:
    import win32api
    import win32con
    import win32gui

    enable_dpi_awareness()
    badges = json.load(sys.stdin)
    instance = win32api.GetModuleHandle(None)
    brush = win32gui.CreateSolidBrush(win32api.RGB(22, 57, 49))

    def paint(handle, message, wparam, lparam):
        if message == win32con.WM_PAINT:
            dc, paint_info = win32gui.BeginPaint(handle)
            win32gui.SetBkMode(dc, win32con.TRANSPARENT)
            win32gui.SetTextColor(dc, win32api.RGB(209, 255, 230))
            win32gui.DrawText(
                dc, win32gui.GetWindowText(handle), -1, win32gui.GetClientRect(handle),
                win32con.DT_CENTER | win32con.DT_VCENTER | win32con.DT_SINGLELINE,
            )
            win32gui.EndPaint(handle, paint_info)
            return 0
        if message == win32con.WM_NCHITTEST:
            return win32con.HTTRANSPARENT
        return win32gui.DefWindowProc(handle, message, wparam, lparam)

    kind = win32gui.WNDCLASS()
    kind.hInstance = instance
    kind.lpszClassName = "JarvisVoicePointerBadge"
    kind.hbrBackground = brush
    kind.lpfnWndProc = paint
    atom = win32gui.RegisterClass(kind)
    extended = (
        win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TRANSPARENT
        | win32con.WS_EX_LAYERED | win32con.WS_EX_TOPMOST
    )
    for number, x, y in badges:
        handle = win32gui.CreateWindowEx(
            extended, atom, str(number), win32con.WS_POPUP, x, y, 30, 24, 0, 0, instance, None,
        )
        win32gui.SetLayeredWindowAttributes(handle, 0, 240, win32con.LWA_ALPHA)
        win32gui.SetWindowPos(
            handle, win32con.HWND_TOPMOST, x, y, 30, 24, win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
        )
        win32gui.UpdateWindow(handle)
    win32gui.PumpMessages()


if __name__ == "__main__":
    main()
