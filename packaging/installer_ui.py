"""The installer's windows, for make-msi.py: one picture each, few words, one main button.

They are Windows Installer's own dialogs in the same .msi, so nothing about how Connect is installed, updated or
removed depends on them. An update started from Connect shows none of them (sharever_connect/updates.py). Sizes are
in Windows Installer's units, a twelfth of the system font's height: three units are four pixels at 100 %.
"""

FONTS = (16, 20, 25, 29, 32)             # the system font's height in pixels at 100, 125, 150, 175 and 200 %
PICTURES = ("welcome", "done")           # scripts/make_installer_art.py draws each one for each of FONTS
WIDTH, HEIGHT = 420, 288
FOOT = 240                               # the picture ends here: a whole number of pixels at every scale
LEFT, RIGHT = 21, 399
ROW, TALL = 252, 24                      # the buttons: top and height
MAIN, SECOND, THIRD = (309, 90), (228, 75), (147, 75)       # left and width
ALONE = (324, 75)                        # beside the progress
BAR = (LEFT, 261, 288, 6)
NAME = "Sharever Connect"

UPDATING = "WIX_UPGRADE_DETECTED"
ENOUGH = "OutOfDiskSpace <> 1"
TIGHT = "OutOfDiskSpace = 1 AND OutOfNoRbDiskSpace = 0"     # room for Connect, not for undoing the install too
FULL = "OutOfDiskSpace = 1 AND OutOfNoRbDiskSpace = 1"

STYLES = (("ConnectTitle", "Segoe UI Semibold", "17", (255, 255, 255)),   # 245, 245, 247 came out black on Windows 11
          ("ConnectWords", "Segoe UI", "10", (189, 178, 181)),
          ("ConnectButton", "Segoe UI", "9", None),
          # The few windows left as they come (an error, no space, "really cancel?") name these three.
          ("WixUI_Font_Normal", "Segoe UI", "8", None), ("WixUI_Font_Bigger", "Segoe UI", "12", None),
          ("WixUI_Font_Title", "Segoe UI Semibold", "9", None))


def add(node, product, art):
    """Put the windows into ``product``. ``node`` makes an element, ``art`` is the folder with the pictures."""
    ui = node(product, "UI", Id="ShareverUI")
    for name, face, size, colour in STYLES:
        look = dict(zip(("Red", "Green", "Blue"), map(str, colour))) if colour else {}
        node(ui, "TextStyle", Id=name, FaceName=face, Size=size, **look)
    node(ui, "Property", Id="DefaultUIFont", Value="WixUI_Font_Normal")
    for bitmap in ("WixUIBannerBmp", "WixUIDialogBmp"):
        node(product, "WixVariable", Id=bitmap, Value=str(art / "banner.bmp"))
    node(product, "UIRef", Id="WixUI_Common")
    for name in ("ErrorDlg", "CancelDlg", "OutOfDiskDlg", "OutOfRbDiskDlg"):
        node(ui, "DialogRef", Id=name)

    # The picture drawn for this display scale, so Windows Installer has nothing to stretch. TextHeight is its own: the
    # system font's height in pixels, which every window here is measured by. (Windows' AppliedDPI in the registry said
    # 96 on a PC at 150 %.)
    for picture in PICTURES:
        for font in FONTS:
            node(product, "Binary", Id=f"{picture}{font}", SourceFile=str(art / f"{picture}-{font}.jpg"))
    node(product, "Property", Id="ConnectFont", Value=str(FONTS[0]))
    for number, font in enumerate(FONTS[1:], 1):
        when = f"TextHeight >= {(FONTS[number - 1] + font) // 2 + 1}"
        if font != FONTS[-1]:
            when += f" AND TextHeight <= {(font + FONTS[number + 1]) // 2}"
        node(product, "SetProperty", when, Id="ConnectFont", Action=f"ConnectFont{font}", Value=str(font),
             After="AppSearch", Sequence="ui")
    # An older Connect is here already: the same window says Update.
    for name, first, update in (("ConnectGo", "Install", "Update"), ("ConnectGoing", "Installing", "Updating"),
                                ("ConnectSays", "Share your worlds. Play together.",
                                 "Your sign-in, worlds and saves stay as they are.")):
        node(product, "Property", Id=name, Value=first)
        node(product, "SetProperty", UPDATING, Id=name, Action=f"{name}Update", Value=update,
             After="FindRelatedProducts", Sequence="ui")

    def window(name, picture, title, words, *buttons, bar=False, **attrs):
        """The picture with the words on it, and below it the buttons on Windows' own light row: Windows paints a
        light edge around every button, whatever lies behind it. ``buttons`` are (id, text, place, events, attributes), the one that has the focus first. An event in square
        brackets sets that property."""
        dialog = node(ui, "Dialog", Id=name, Width=str(WIDTH), Height=str(HEIGHT), Title=NAME, **attrs)
        for key, text, (left, width), events, more in buttons:
            control = node(dialog, "Control", Id=key, Type="PushButton", X=str(left), Y=str(ROW), Width=str(width),
                           Height=str(TALL), Text="{\\ConnectButton}" + text, **more)
            for number, (event, value, when) in enumerate(events, 1):
                what = {"Property": event[1:-1]} if event.startswith("[") else {"Event": event}
                node(control, "Publish", when, Value=value, Order=str(number), **what)
        if bar:
            left, top, width, height = BAR
            control = node(dialog, "Control", Id="Bar", Type="ProgressBar", X=str(left), Y=str(top), Width=str(width),
                           Height=str(height), Text="Progress",
                           TabSkip="no")   # outside the tab order Windows Installer left the window's title undrawn
            node(control, "Subscribe", Event="SetProgress", Attribute="Progress")
        node(dialog, "Control", Id="Picture", Type="Bitmap", X="0", Y="0", Width=str(WIDTH), Height=str(FOOT),
             TabSkip="no", Text=f"{picture}[ConnectFont]")
        for key, text, top, tall, style in (("Title", title, 183, 26, "ConnectTitle"),
                                            ("Words", words, 210, 28, "ConnectWords")):
            if text:
                node(dialog, "Control", Id=key, Type="Text", X=str(LEFT), Y=str(top), Width=str(RIGHT - LEFT),
                     Height=str(tall), Transparent="yes", NoPrefix="yes", Text="{\\%s}%s" % (style, text))
        return dialog

    # What the main button does once there's room for Connect; Windows Installer's own words when there isn't.
    go = (("[ConnectBegan]", "1", "1"), ("EndDialog", "Return", ENOUGH), ("SpawnDialog", "OutOfRbDiskDlg", TIGHT),
          ("SpawnDialog", "OutOfDiskDlg", FULL))
    on, leave = ("EndDialog", "Return", "1"), (("EndDialog", "Exit", "1"),)
    enter, escape = {"Default": "yes"}, {"Cancel": "yes"}

    window("ConnectWelcome", "welcome", NAME, "[ConnectSays]",
           ("Go", "[ConnectGo]", MAIN, go, enter), ("Cancel", "Cancel", SECOND, leave, escape), TrackDiskSpace="yes")
    window("ConnectAgain", "welcome", "Connect is already installed",
           "Repair puts missing files back. Remove keeps your world saves.",
           ("Repair", "Repair", MAIN, (("ReinstallMode", "ecmus", "1"), ("Reinstall", "All", "1"),
                                       ("[ConnectGoing]", "Repairing", "1"), on), enter),
           ("Remove", "Remove", SECOND, (("Remove", "All", "1"), ("[ConnectGoing]", "Removing", "1"),
                                       ("[ConnectGone]", "1", "1"), on), {}),
           ("Cancel", "Close", THIRD, leave, escape))
    window("ConnectProgress", "welcome", "[ConnectGoing]\u2026", "",
           ("Cancel", "Cancel", ALONE, (("SpawnDialog", "CancelDlg", "1"),), {**enter, **escape}), bar=True,
           Modeless="yes")
    window("ConnectDone", "done", "Connect is ready", "",
           ("Open", "Open Connect", MAIN, (("DoAction", "LaunchConnect", "1"), on), enter),
           ("Close", "Close", SECOND, (on,), escape))
    window("ConnectRemoved", "welcome", "Connect is removed", "Your world saves are still on this PC.",
           ("Close", "Close", MAIN, (on,), {**enter, **escape}))
    window("ConnectFailed", "welcome", "That didn\u2019t work",
           "Nothing on this PC was changed. Restart it, then open this file again.",
           ("Close", "Close", MAIN, leave, {**enter, **escape}))
    window("ConnectStopped", "welcome", "Stopped", "Nothing on this PC was changed.",
           ("Close", "Close", MAIN, leave, {**enter, **escape}))

    # Connect is open. The names of these two are Windows Installer's: it opens the first one itself, and the second
    # only when Windows' Restart Manager is off. It wants its list of what's open in both.
    for name, text, events in (("MsiRMFilesInUse", "Close it", (on, ("RMShutdownAndRestart", "0", "1"))),
                               ("FilesInUse", "Try again", (("EndDialog", "Retry", "1"),))):
        dialog = window(name, "welcome", "Connect is open", "It has to close first. If a world runs on this PC, use "
                        "Save and stop there before you go on.", ("Go", text, MAIN, events, enter),
                        ("Cancel", "Cancel", SECOND, leave, escape), KeepModeless="yes")
        if name == "FilesInUse":   # this one has to have an Ignore too; files in use would only change after a restart
            ignore = node(dialog, "Control", Id="Ignore", Type="PushButton", X=str(THIRD[0]), Y=str(ROW),
                          Width=str(THIRD[1]), Height=str(TALL), Text="Ignore", Hidden="yes", TabSkip="yes")
            node(ignore, "Publish", "1", Event="EndDialog", Value="Ignore")
        node(dialog, "Control", Id="List", Type="ListBox", X=str(LEFT), Y="150", Width="60", Height="20",
             Property="FileInUseProcess", Hidden="yes", TabSkip="yes")

    sequence = node(ui, "InstallUISequence")
    for name, when, attrs in (("ConnectWelcome", "NOT Installed", {"Before": "ConnectAgain"}),
                              ("ConnectAgain", "Installed AND NOT RESUME AND NOT Preselected",
                               {"Before": "ConnectProgress"}),
                              ("ConnectProgress", "1", {"Before": "ExecuteAction"}),
                              ("ConnectRemoved", "ConnectGone", {"After": "ExecuteAction"}),
                              ("ConnectDone", "NOT ConnectGone", {"OnExit": "success"}),
                              ("ConnectFailed", "1", {"OnExit": "error"}),
                              ("ConnectStopped", "ConnectBegan", {"OnExit": "cancel"})):
        node(sequence, "Show", when, Dialog=name, **attrs)
    # Unpacking the files without installing (msiexec /a) needs its three last windows named too. Nothing is ready then.
    sequence = node(ui, "AdminUISequence")
    for name, when, end in (("ConnectDone", "0", "success"), ("ConnectFailed", "1", "error"),
                            ("ConnectStopped", "ConnectBegan", "cancel")):
        node(sequence, "Show", when, Dialog=name, OnExit=end)
