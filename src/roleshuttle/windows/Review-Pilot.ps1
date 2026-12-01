$ErrorActionPreference = 'Stop'
$desktop = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'desktop.json') -Raw | ConvertFrom-Json
if (!(Test-Path -LiteralPath $desktop.python -PathType Leaf) -or ![IO.Path]::IsPathRooted($desktop.profile)) {
    throw 'The active RoleShuttle desktop configuration is invalid'
}
$previous = $env:ROLESHUTTLE_HOME
$env:ROLESHUTTLE_HOME = $desktop.profile
try {
    $pilotArgs = @(if ($args.Count -gt 0) { $args } else { 'report' })
    & $desktop.python -I -B -m roleshuttle review-pilot @pilotArgs
    $result = $LASTEXITCODE
} finally {
    $env:ROLESHUTTLE_HOME = $previous
}
exit $result
