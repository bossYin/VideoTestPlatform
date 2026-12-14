$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PYTHONPATH = "$root\.deps;$root\api"
Push-Location $root
try {
    & python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 @args
}
finally {
    Pop-Location
}