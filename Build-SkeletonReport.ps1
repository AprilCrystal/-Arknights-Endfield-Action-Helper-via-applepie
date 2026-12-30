[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string[]] $LogPath,
    [string] $OutputPath = (Join-Path $PSScriptRoot 'F8-Analysis.md'),
    [switch] $Details
)
$ErrorActionPreference = 'Stop'
$files = foreach ($pattern in $LogPath) {
    if (Test-Path -LiteralPath $pattern -PathType Leaf) {
        (Get-Item -LiteralPath $pattern).FullName
    } else {
        (Get-ChildItem -Path $pattern -File -ErrorAction Stop).FullName
    }
}
if (-not $files) { throw '没有可读取的日志' }
$options = @('-o', $OutputPath)
if ($Details) { $options += '--details' }
python (Join-Path $PSScriptRoot 'TraceReport.py') @options @files
if ($LASTEXITCODE -ne 0) { throw 'F8 日志分析失败' }
Get-Item -LiteralPath $OutputPath, ([IO.Path]::ChangeExtension($OutputPath, '.tsv')) | Select-Object -ExpandProperty FullName
