$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

# Draw the native vector mark at each Windows icon size (PNG frames in an ICO).
function RoundedRect($x, $y, $w, $h, $r) {
    $path = New-Object System.Drawing.Drawing2D.GraphicsPath
    $d = 2 * $r
    $path.AddArc($x, $y, $d, $d, 180, 90)
    $path.AddArc(($x + $w - $d), $y, $d, $d, 270, 90)
    $path.AddArc(($x + $w - $d), ($y + $h - $d), $d, $d, 0, 90)
    $path.AddArc($x, ($y + $h - $d), $d, $d, 90, 90)
    $path.CloseFigure()
    return ,$path
}

$sizes = @(16, 24, 32, 48, 64, 128, 256)
$frames = @()
foreach ($size in $sizes) {
    $bmp = New-Object System.Drawing.Bitmap($size, $size)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = 'AntiAlias'
    $g.ScaleTransform(($size / 256.0), ($size / 256.0))
    $bg = New-Object System.Drawing.SolidBrush([System.Drawing.ColorTranslator]::FromHtml('#16171a'))
    $fg = New-Object System.Drawing.SolidBrush([System.Drawing.ColorTranslator]::FromHtml('#ecebff'))
    $path = RoundedRect 8 8 240 240 48
    $g.FillPath($bg, $path)
    $path.Dispose()
    $colors = @('#8f87ea', '#5dcaa5', '#efa127', '#65b8e8')
    $knobs = @(92, 156, 68, 128)
    for ($i = 0; $i -lt 4; $i++) {
        $y = 62 + $i * 44
        $pen = New-Object System.Drawing.Pen([System.Drawing.ColorTranslator]::FromHtml($colors[$i]), 12)
        $pen.StartCap = 'Round'
        $pen.EndCap = 'Round'
        $g.DrawLine($pen, 52, $y, 204, $y)
        $pen.Dispose()
        $path = RoundedRect $knobs[$i] ($y - 18) 20 36 5
        $g.FillPath($fg, $path)
        $border = New-Object System.Drawing.Pen($bg.Color, 4)
        $g.DrawPath($border, $path)
        $border.Dispose()
        $path.Dispose()
    }
    $stream = New-Object System.IO.MemoryStream
    $bmp.Save($stream, [System.Drawing.Imaging.ImageFormat]::Png)
    $frames += ,$stream.ToArray()
    $stream.Dispose()
    $g.Dispose()
    $bmp.Dispose()
    $bg.Dispose()
    $fg.Dispose()
}
$file = [System.IO.File]::Create((Join-Path $PSScriptRoot '../assets/stemdeck.ico'))
$writer = New-Object System.IO.BinaryWriter($file)
$writer.Write([uint16]0)
$writer.Write([uint16]1)
$writer.Write([uint16]$sizes.Count)
$offset = 6 + 16 * $sizes.Count
for ($i = 0; $i -lt $sizes.Count; $i++) {
    $dimension = $sizes[$i] % 256
    $writer.Write([byte]$dimension)
    $writer.Write([byte]$dimension)
    $writer.Write([uint16]0)
    $writer.Write([uint16]1)
    $writer.Write([uint16]32)
    $writer.Write([uint32]$frames[$i].Length)
    $writer.Write([uint32]$offset)
    $offset += $frames[$i].Length
}
foreach ($frame in $frames) { $writer.Write([byte[]]$frame) }
$writer.Dispose()
