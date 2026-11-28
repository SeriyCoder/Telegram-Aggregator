$projectRoot = Split-Path -Parent $PSScriptRoot
$python = (Resolve-Path -LiteralPath (Join-Path $projectRoot ".venv\Scripts\python.exe")).Path
$servers = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
    $_.ExecutablePath -eq $python -and
    $_.CommandLine -match '(?i)(?:^|\s)-m\s+telegram_knowledge_base\s+web(?:\s|$)'
}

foreach ($server in $servers) {
    Stop-Process -Id $server.ProcessId
}

foreach ($server in $servers) {
    Wait-Process -Id $server.ProcessId -Timeout 5 -ErrorAction SilentlyContinue
    if (Get-Process -Id $server.ProcessId -ErrorAction SilentlyContinue) {
        throw "The local GUI server did not stop."
    }
}
