$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw 'The Windows .NET Framework 4.x C# compiler was not found.'
}
$source = Join-Path $PSScriptRoot 'magnetic_console\bridge\YixiBridge.cs'
$output = Join-Path $PSScriptRoot 'magnetic_console\bridge\YixiStreamBridge_v2.exe'
& $compiler /nologo /codepage:65001 /platform:x86 /target:exe /reference:System.Web.Extensions.dll "/out:$output" $source
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
