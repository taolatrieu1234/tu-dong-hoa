import json
import subprocess


def inspect_window_uia_controls(
    hwnd: int,
    max_y: int | None = None,
    min_y: int | None = None,
    max_items: int = 120,
    include_types: tuple[str, ...] = (
        "Button",
        "SplitButton",
        "ToggleButton",
        "RadioButton",
        "MenuItem",
        "Edit",
        "Spinner",
        "ComboBox",
        "CheckBox",
        "ListItem",
    ),
    timeout_s: float = 12.0,
) -> list[dict]:
    """
    Doc cay Windows UI Automation (UIAutomationClient) cho cua so Paint / Dialog.
    Loc ControlType va IsOffscreen ngay trong C++ UIA (OrCondition + AndCondition) de dat toc do cao.
    """
    types_ps = ", ".join(f'"{t}"' for t in include_types)
    max_y_val = "$null" if max_y is None else str(int(max_y))
    min_y_val = "$null" if min_y is None else str(int(min_y))

    ps_script = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]{int(hwnd)})
if (-not $root) {{ '[]'; exit 0 }}

$typeConds = New-Object System.Collections.Generic.List[System.Windows.Automation.Condition]
foreach ($tName in @({types_ps})) {{
    try {{
        $ct = [System.Windows.Automation.ControlType]::$tName
        if ($ct) {{
            $typeConds.Add((New-Object System.Windows.Automation.PropertyCondition(
                [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
                $ct
            )))
        }}
    }} catch {{}}
}}

if ($typeConds.Count -eq 0) {{ '[]'; exit 0 }}
if ($typeConds.Count -eq 1) {{
    $typeFilter = $typeConds[0]
}} else {{
    $typeFilter = New-Object System.Windows.Automation.OrCondition($typeConds.ToArray())
}}

$onScreenCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::IsOffscreenProperty,
    $false
)
$enabledCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::IsEnabledProperty,
    $true
)
$finalCond = New-Object System.Windows.Automation.AndCondition($typeFilter, $onScreenCond, $enabledCond)

$nodes = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $finalCond)

$maxY = {max_y_val}
$minY = {min_y_val}
$items = New-Object System.Collections.Generic.List[object]

foreach ($el in $nodes) {{
    if ($items.Count -ge {int(max_items)}) {{ break }}
    try {{
        $cur = $el.Current
        $r = $cur.BoundingRectangle
        if ([double]::IsInfinity($r.Width) -or [double]::IsNaN($r.Width)) {{ continue }}
        if ($r.Width -lt 4 -or $r.Height -lt 4) {{ continue }}
        if ($null -ne $maxY -and $r.Top -gt $maxY) {{ continue }}
        if ($null -ne $minY -and $r.Bottom -lt $minY) {{ continue }}

        $ctype = ($cur.ControlType.ProgrammaticName -replace '^ControlType\\.', '')
        $items.Add([PSCustomObject]@{{
            id = $items.Count + 1
            name = [string]$cur.Name
            automationId = [string]$cur.AutomationId
            controlType = $ctype
            left = [int][Math]::Round($r.Left)
            top = [int][Math]::Round($r.Top)
            width = [int][Math]::Round($r.Width)
            height = [int][Math]::Round($r.Height)
            cx = [int][Math]::Round($r.Left + $r.Width / 2.0)
            cy = [int][Math]::Round($r.Top + $r.Height / 2.0)
        }})
    }} catch {{}}
}}

if ($items.Count -eq 0) {{ '[]' }} else {{ $items | ConvertTo-Json -Compress }}
"""

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            creationflags=creation_flags,
        )
    except Exception:
        return []

    if res.returncode != 0:
        return []

    raw = (res.stdout or "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return [parsed]
        if isinstance(parsed, list):
            return parsed
    except Exception:
        pass
    return []


def observe_window_uia_tree(
    hwnd: int,
    max_items: int = 120,
    max_text_chars: int = 2800,
    budget_ms: int = 2400,
    max_visit: int = 1400,
    timeout_s: float = 6.0,
) -> dict:
    """
    Quet nhanh cay UIA bang BFS ControlViewWalker co gioi han thoi gian (Stopwatch)
    va so node duyet, tranh treo tren Electron/Chrome/IDE.
    Dong thoi trich xuat text hien thi (<UNTRUSTED_SCREEN_TEXT>) va an truong password.
    """
    if not hwnd:
        return {"elements": [], "screen_text": "", "truncated": False, "elapsed_ms": 0}

    ps_script = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$sw = [System.Diagnostics.Stopwatch]::StartNew()
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]{int(hwnd)})
if (-not $root) {{
    '{{"elements":[],"screen_text":"","truncated":false,"elapsed_ms":0}}'; exit 0
}}

$interactiveTypes = @(
    "Button", "SplitButton", "ToggleButton", "RadioButton",
    "MenuItem", "Edit", "Spinner", "ComboBox", "CheckBox",
    "ListItem", "TabItem", "Hyperlink", "TreeItem", "DataItem"
)
$textTypes = @("Text", "Document", "Edit")

$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$queue = New-Object System.Collections.Generic.Queue[System.Windows.Automation.AutomationElement]
$queue.Enqueue($root)

$elements = New-Object System.Collections.Generic.List[object]
$texts = New-Object System.Collections.Generic.List[string]
$seenText = New-Object System.Collections.Generic.HashSet[string]
$textLen = 0
$visited = 0
$truncated = $false

while ($queue.Count -gt 0) {{
    if ($sw.ElapsedMilliseconds -ge {int(budget_ms)} -or $visited -ge {int(max_visit)}) {{
        $truncated = $true
        break
    }}
    $el = $queue.Dequeue()
    $visited++
    try {{
        $cur = $el.Current
        if (-not $cur.IsOffscreen) {{
            $ctype = ($cur.ControlType.ProgrammaticName -replace '^ControlType\\.', '')
            $name = ([string]$cur.Name).Trim()
            $isPwd = [bool]$cur.IsPassword
            $valText = ""
            if ($isPwd) {{
                $valText = "[REDACTED_PASSWORD]"
            }} elseif ($ctype -eq "Edit" -or $ctype -eq "Document" -or $ctype -eq "ComboBox") {{
                $vp = $null
                if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {{
                    $valText = ([string]$vp.Current.Value).Trim()
                }}
            }}

            if ($cur.IsEnabled -and ($interactiveTypes -contains $ctype) -and $elements.Count -lt {int(max_items)}) {{
                $r = $cur.BoundingRectangle
                if (-not [double]::IsInfinity($r.Width) -and -not [double]::IsNaN($r.Width) -and $r.Width -ge 4 -and $r.Height -ge 4) {{
                    $hintVal = $valText
                    if ($hintVal.Length -gt 80) {{ $hintVal = $hintVal.Substring(0, 80) }}
                    $elements.Add([PSCustomObject]@{{
                        name = if ($name.Length -gt 90) {{ $name.Substring(0, 90) }} else {{ $name }}
                        automationId = [string]$cur.AutomationId
                        controlType = $ctype
                        isPassword = $isPwd
                        hasFocus = [bool]$cur.HasKeyboardFocus
                        valueHint = $hintVal
                        left = [int][Math]::Round($r.Left)
                        top = [int][Math]::Round($r.Top)
                        width = [int][Math]::Round($r.Width)
                        height = [int][Math]::Round($r.Height)
                        cx = [int][Math]::Round($r.Left + $r.Width / 2.0)
                        cy = [int][Math]::Round($r.Top + $r.Height / 2.0)
                    }})
                }}
            }}

            if (($textTypes -contains $ctype) -and $textLen -lt {int(max_text_chars)}) {{
                $snippet = if ($isPwd) {{ "[REDACTED_PASSWORD]" }} elseif ($valText) {{ $valText }} else {{ $name }}
                $snippet = ($snippet -replace '\\s+', ' ').Trim()
                if ($snippet.Length -ge 2 -and $seenText.Add($snippet)) {{
                    if ($snippet.Length -gt 240) {{ $snippet = $snippet.Substring(0, 240) }}
                    $texts.Add($snippet)
                    $textLen += $snippet.Length + 1
                }}
            }}
        }}

        $child = $walker.GetFirstChild($el)
        $sibCount = 0
        while ($null -ne $child -and $sibCount -lt 120) {{
            $queue.Enqueue($child)
            $child = $walker.GetNextSibling($child)
            $sibCount++
        }}
    }} catch {{}}
}}

$outObj = [PSCustomObject]@{{
    elements = $elements
    screen_text = ($texts -join "`n")
    truncated = $truncated
    elapsed_ms = [int]$sw.ElapsedMilliseconds
}}
$outObj | ConvertTo-Json -Depth 4 -Compress
"""

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            creationflags=creation_flags,
        )
    except Exception:
        return {"elements": [], "screen_text": "", "truncated": True, "elapsed_ms": int(timeout_s * 1000)}

    if res.returncode != 0:
        return {"elements": [], "screen_text": "", "truncated": False, "elapsed_ms": 0}

    raw = (res.stdout or "").strip()
    if not raw:
        return {"elements": [], "screen_text": "", "truncated": False, "elapsed_ms": 0}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            elems = parsed.get("elements") or []
            if isinstance(elems, dict):
                elems = [elems]
            return {
                "elements": elems,
                "screen_text": str(parsed.get("screen_text") or ""),
                "truncated": bool(parsed.get("truncated")),
                "elapsed_ms": int(parsed.get("elapsed_ms") or 0),
            }
    except Exception:
        pass
    return {"elements": [], "screen_text": "", "truncated": False, "elapsed_ms": 0}
