$ErrorActionPreference = 'Stop'

function Test-Ollama {
    param([int]$Port)

    try {
        $response = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/version" `
            -UseBasicParsing -TimeoutSec 2 -MaximumRedirection 0
        return [bool]$response.version
    } catch {
        return $false
    }
}

function Start-LocalOllama {
    param([int]$Port)

    $startupLock = [Threading.Mutex]::new($false, "Local\AIShoppingAnalyzer.Ollama.$Port")
    $hasLock = $false
    try {
        try {
            $hasLock = $startupLock.WaitOne(45000)
        } catch [Threading.AbandonedMutexException] {
            $hasLock = $true
        }
        if (-not $hasLock) {
            throw 'Timed out waiting for another start-ai invocation.'
        }
        if (Test-Ollama $Port) {
            Write-Host "Using the running Ollama on port $Port."
            return
        }
        if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
            throw "Port $Port is busy, but the Ollama API did not respond on 127.0.0.1."
        }
        $ollama = Get-Command ollama.exe -ErrorAction SilentlyContinue
        if (-not $ollama) {
            throw 'Ollama is missing from PATH. Install Ollama for Windows.'
        }

        $previousHost = $env:OLLAMA_HOST
        $previousCloud = $env:OLLAMA_NO_CLOUD
        try {
            $env:OLLAMA_HOST = "127.0.0.1:$Port"
            $env:OLLAMA_NO_CLOUD = '1'
            $server = Start-Process -FilePath $ollama.Source -ArgumentList 'serve' -WindowStyle Hidden -PassThru
        } finally {
            $env:OLLAMA_HOST = $previousHost
            $env:OLLAMA_NO_CLOUD = $previousCloud
        }

        $deadline = [DateTime]::UtcNow.AddSeconds(30)
        do {
            if (Test-Ollama $Port) {
                Write-Host "Started local Ollama on port $Port."
                return
            }
            if ($server.HasExited) {
                throw "Ollama exited with code $($server.ExitCode) before the API became ready on port $Port."
            }
            Start-Sleep -Milliseconds 500
        } while ([DateTime]::UtcNow -lt $deadline)
        throw "Ollama did not become ready on port $Port within 30 seconds."
    } finally {
        if ($hasLock) {
            $startupLock.ReleaseMutex()
        }
        $startupLock.Dispose()
    }
}

try {
    $dockerOs = docker info --format '{{.OSType}}'
    if ($LASTEXITCODE -ne 0 -or $dockerOs -ne 'linux') {
        throw 'Start Docker Desktop with Linux containers and try again.'
    }
    $composeJson = docker compose config --format json
    if ($LASTEXITCODE -ne 0) {
        throw 'Compose configuration is invalid. Check the environment files listed in the README.'
    }
    $services = ($composeJson -join "`n" | ConvertFrom-Json).services
    $reportUrl = [uri]$services.'llm-worker'.environment.LLM_BASE_URL
    $receiptEnv = $services.worker.environment
    $visionEnabled = $null -eq $receiptEnv.RECEIPT_VLM_ENABLED -or
        $receiptEnv.RECEIPT_VLM_ENABLED -match '^(1|on|t|true|y|yes)$'

    $ollamaReady = $false
    try {
        if ($visionEnabled -and ([uri]$receiptEnv.RECEIPT_VLM_BASE_URL).Port -ne $reportUrl.Port) {
            throw 'LLM_BASE_URL and RECEIPT_VLM_BASE_URL must use the same Ollama port for start-ai.'
        }
        Start-LocalOllama $reportUrl.Port
        $ollamaReady = $true
    } catch {
        Write-Warning $_.Exception.Message
    }

    docker compose up -d --wait --wait-timeout 180
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
    if (-not $ollamaReady) {
        Write-Warning 'Compose is up. Ollama checks could not run.'
        exit 1
    }

    $probe = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'check_ollama.py')
    $probe | docker compose exec -T llm-worker python - reports
    $workerChecksPassed = $LASTEXITCODE -eq 0
    if ($visionEnabled) {
        $probe | docker compose exec -T worker python - receipts
        $workerChecksPassed = ($LASTEXITCODE -eq 0) -and $workerChecksPassed
    }
    if (-not $workerChecksPassed) {
        Write-Warning 'Compose is up. One or more Ollama model checks failed.'
        exit 1
    }
    Write-Host 'Compose is up and the configured Ollama models are available.'
} catch {
    Write-Error -ErrorAction Continue $_.Exception.Message
    exit 1
}
exit 0
