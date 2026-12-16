[CmdletBinding()]
param(
    [string]$Region = "us-east-1",
    [string]$Cluster = "wh-ephemeris-prod",
    [string]$Service = "wh-ephemeris-prod",
    [string]$ContainerName = "app",
    [string]$Dockerfile = "docker/Dockerfile.enhanced",
    [string]$RepositoryUri,
    [switch]$SizingOnly,
    [int]$TaskCpu,
    [int]$TaskMemory,
    [switch]$Apply,
    [switch]$AllowDirtySource
)

$ErrorActionPreference = "Stop"
$expectedAccountId = "207415879758"

if ($SizingOnly -and ($TaskCpu -le 0 -or $TaskMemory -le 0)) {
    throw "-SizingOnly requires positive -TaskCpu and -TaskMemory values."
}
if (-not $SizingOnly -and ($TaskCpu -gt 0 -or $TaskMemory -gt 0)) {
    throw "Pass -TaskCpu and -TaskMemory only with -SizingOnly."
}

# CURRENT PRODUCTION BASELINE (observed 2026-12-16 in AWS account 207415879758):
#   ECS cluster/service: wh-ephemeris-prod
#   Task definition:     wh-ephemeris-prod:6
#   Fargate sizing:      256 CPU units / 512 MiB (0.25 vCPU / 0.5 GiB)
#   Desired tasks:       1
#
# The live ECS service is queried every run and is authoritative. This script
# clones its active task definition, changes only the app image, then updates
# the service. It does not run Terraform or change networking, sizing, env vars,
# secrets, storage, or desired count. Without -Apply it performs a read-only
# preview. Use -AllowDirtySource only when intentionally deploying uncommitted
# workspace content; that image receives a unique dirty tag.

$repoRoot = Split-Path -Parent $PSScriptRoot

function Resolve-AwsCliV2 {
    $candidates = @()
    if ($env:LOCALAPPDATA) {
        $candidates += Join-Path $env:LOCALAPPDATA "Programs\Amazon\AWSCLIV2\aws.exe"
    }
    if ($env:ProgramFiles) {
        $candidates += Join-Path $env:ProgramFiles "Amazon\AWSCLIV2\aws.exe"
    }
    $programFilesX86 = [Environment]::GetEnvironmentVariable("ProgramFiles(x86)")
    if ($programFilesX86) {
        $candidates += Join-Path $programFilesX86 "Amazon\AWSCLIV2\aws.exe"
    }
    $pathAws = Get-Command aws.exe -ErrorAction SilentlyContinue
    if ($pathAws) { $candidates += $pathAws.Source }

    foreach ($candidate in ($candidates | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $candidate)) { continue }
        $versionText = (& $candidate --version 2>&1 | Out-String).Trim()
        if ($versionText -match "aws-cli/2\.") { return $candidate }
    }
    throw "AWS CLI v2 was not found. Install AWS CLI v2 or add aws.exe to PATH."
}

function Initialize-AwsTlsBundle {
    if ($env:AWS_CA_BUNDLE) {
        if (-not (Test-Path -LiteralPath $env:AWS_CA_BUNDLE)) {
            throw "AWS_CA_BUNDLE is set but the file does not exist: $env:AWS_CA_BUNDLE"
        }
        return
    }

    $bundlePath = Join-Path ([IO.Path]::GetTempPath()) ("whathoroscope-deploy-ca-" + [Guid]::NewGuid().ToString("N") + ".pem")
    $pemCertificates = [System.Collections.Generic.List[string]]::new()
    foreach ($storeSpec in @(@("CurrentUser", "Root"), @("CurrentUser", "CA"), @("LocalMachine", "Root"), @("LocalMachine", "CA"))) {
        $location = [System.Security.Cryptography.X509Certificates.StoreLocation]$storeSpec[0]
        $store = [System.Security.Cryptography.X509Certificates.X509Store]::new($storeSpec[1], $location)
        try {
            $store.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadOnly)
            foreach ($certificate in $store.Certificates) {
                $base64 = [Convert]::ToBase64String($certificate.Export([System.Security.Cryptography.X509Certificates.X509ContentType]::Cert))
                $lines = for ($index = 0; $index -lt $base64.Length; $index += 64) {
                    $base64.Substring($index, [Math]::Min(64, $base64.Length - $index))
                }
                $pemCertificates.Add("-----BEGIN CERTIFICATE-----`n$($lines -join "`n")`n-----END CERTIFICATE-----")
            }
        } finally {
            $store.Close()
        }
    }
    if ($pemCertificates.Count -eq 0) { throw "No trusted Windows CA certificates were found for AWS TLS validation." }

    [IO.File]::WriteAllText($bundlePath, ($pemCertificates -join "`n"), [Text.UTF8Encoding]::new($false))
    $env:AWS_CA_BUNDLE = $bundlePath
    $script:GeneratedCaBundlePath = $bundlePath
}

$script:AwsExe = Resolve-AwsCliV2

function Invoke-AwsText {
    param([Parameter(Mandatory)][string[]]$Arguments)
    $output = & $script:AwsExe @Arguments 2>&1
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        $detail = ($output | ForEach-Object { "$($_)" }) -join [Environment]::NewLine
        if ($detail -match "CERTIFICATE_VERIFY_FAILED|SSL validation failed") {
            throw "AWS CLI TLS certificate validation failed. Configure the trusted CA with AWS_CA_BUNDLE; this script intentionally does not disable TLS verification. Details: $detail"
        }
        throw "AWS CLI failed (exit $exitCode): $detail"
    }
    return (($output | ForEach-Object { "$($_)" }) -join [Environment]::NewLine).Trim()
}

function Invoke-AwsJson {
    param([Parameter(Mandatory)][string[]]$Arguments)
    $jsonText = Invoke-AwsText -Arguments $Arguments
    try {
        return $jsonText | ConvertFrom-Json
    }
    catch {
        throw "AWS CLI returned invalid JSON: $($_.Exception.Message)"
    }
}

function Assert-NativeSuccess {
    param([Parameter(Mandatory)][string]$Operation)
    if ($LASTEXITCODE -ne 0) { throw "$Operation failed (exit $LASTEXITCODE)." }
}

function Invoke-DockerCommand {
    param(
        [Parameter(Mandatory)][string[]]$Arguments,
        [Parameter(Mandatory)][string]$Operation,
        [string]$InputText,
        [switch]$Quiet
    )
    $previousPreference = $ErrorActionPreference
    try {
        # Docker Desktop may write harmless host capability warnings to stderr.
        # Keep those from terminating the script; rely on Docker's exit code.
        $ErrorActionPreference = "Continue"
        if ($PSBoundParameters.ContainsKey("InputText")) {
            $InputText | & $script:DockerExe @Arguments | Out-Null
        } elseif ($Quiet) {
            & $script:DockerExe @Arguments *> $null
        } else {
            & $script:DockerExe @Arguments
        }
        $exitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($exitCode -ne 0) { throw "$Operation failed (exit $exitCode)." }
}

Push-Location $repoRoot
$script:GeneratedCaBundlePath = $null
try {
    Initialize-AwsTlsBundle
    $awsVersion = (& $script:AwsExe --version 2>&1 | Out-String).Trim()
    Write-Host "AWS CLI: $awsVersion"
    Write-Host "Production target: $Cluster / $Service ($Region)"
    Write-Host "Observed production baseline: account $expectedAccountId, wh-ephemeris-prod:6, 256 CPU / 512 MiB, desired count 1."

    $accountId = Invoke-AwsText -Arguments @(
        "sts", "get-caller-identity", "--query", "Account", "--output", "text", "--region", $Region
    )
    if ($accountId -ne $expectedAccountId) {
        throw "AWS account mismatch. Expected $expectedAccountId, received $accountId."
    }

    $serviceResponse = Invoke-AwsJson -Arguments @(
        "ecs", "describe-services", "--cluster", $Cluster, "--services", $Service,
        "--region", $Region, "--output", "json"
    )
    if (@($serviceResponse.failures).Count -gt 0 -or @($serviceResponse.services).Count -ne 1) {
        throw "Could not find exactly one ECS service named '$Service' in '$Cluster'."
    }
    $serviceInfo = $serviceResponse.services[0]
    $currentTaskDefinitionArn = $serviceInfo.taskDefinition
    if (-not $currentTaskDefinitionArn) { throw "The ECS service has no active task definition." }

    $taskDefinitionResponse = Invoke-AwsJson -Arguments @(
        "ecs", "describe-task-definition", "--task-definition", $currentTaskDefinitionArn,
        "--include", "TAGS", "--region", $Region, "--output", "json"
    )
    $taskDefinition = $taskDefinitionResponse.taskDefinition
    if (-not $taskDefinition) { throw "Could not read the service's active task definition." }

    $appContainer = @($taskDefinition.containerDefinitions | Where-Object { $_.name -eq $ContainerName })
    if ($appContainer.Count -ne 1) {
        $knownNames = @($taskDefinition.containerDefinitions | ForEach-Object { $_.name }) -join ", "
        throw "Expected one container named '$ContainerName'. Found: $knownNames. Pass the correct -ContainerName."
    }

    $currentImage = $appContainer[0].image
    $currentRevision = "$($taskDefinition.family):$($taskDefinition.revision)"
    $cpu = if ($taskDefinition.cpu) { $taskDefinition.cpu } else { "not set" }
    $memory = if ($taskDefinition.memory) { $taskDefinition.memory } else { "not set" }
    $desiredCount = $serviceInfo.desiredCount
    $runningCount = $serviceInfo.runningCount

    if (-not $RepositoryUri) {
        $imageWithoutDigest = ($currentImage -split "@", 2)[0]
        if ($imageWithoutDigest -notmatch "\.dkr\.ecr\.[^/]+\.amazonaws\.com/") {
            throw "Cannot infer the ECR repository from current image '$currentImage'. Pass -RepositoryUri explicitly."
        }
        $RepositoryUri = $imageWithoutDigest -replace ":[^/:]+$", ""
    }
    $registry = ($RepositoryUri -split "/", 2)[0]
    if ($registry -notmatch "^$expectedAccountId\.dkr\.ecr\.$([regex]::Escape($Region))\.") {
        throw "Repository '$RepositoryUri' is not in expected AWS account/region $expectedAccountId/$Region."
    }

    $gitCommit = (& git -C $repoRoot rev-parse --short=12 HEAD 2>&1 | Out-String).Trim()
    Assert-NativeSuccess -Operation "Read Git commit"
    if ($gitCommit -notmatch "^[0-9a-fA-F]{7,40}$") { throw "Could not determine the source Git commit." }
    $previousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $gitStatusOutput = @(& git -C $repoRoot status --porcelain=v1 --untracked-files=normal 2>&1)
        $gitStatusExitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }
    if ($gitStatusExitCode -ne 0) { throw "Check Git working tree failed (exit $gitStatusExitCode)." }
    $dirtyEntries = @($gitStatusOutput | ForEach-Object { "$($_)" } | Where-Object { $_ -match '^[ MADRCU?!]{2}\s' })
    $isDirty = $dirtyEntries.Count -gt 0
    if ($Apply -and -not $SizingOnly -and $isDirty -and -not $AllowDirtySource) {
        throw "The working tree has $($dirtyEntries.Count) changed/untracked entries. Commit or stash them, or explicitly pass -AllowDirtySource."
    }

    if ($SizingOnly) {
        $newImage = $currentImage
    } else {
        $stamp = [DateTime]::UtcNow.ToString("yyyyMMddHHmmss")
        $dirtyTag = if ($isDirty) { "-dirty" } else { "" }
        $imageTag = "prod-$gitCommit$dirtyTag-$stamp"
        $newImage = "${RepositoryUri}:${imageTag}"
    }
    $architecture = if ($taskDefinition.runtimePlatform.cpuArchitecture) {
        $taskDefinition.runtimePlatform.cpuArchitecture
    } else { "X86_64" }
    $platform = if ($architecture -eq "ARM64") { "linux/arm64" } else { "linux/amd64" }
    $dockerfilePath = Join-Path $repoRoot $Dockerfile
    if (-not (Test-Path -LiteralPath $dockerfilePath)) { throw "Dockerfile not found: $dockerfilePath" }

    Write-Host "Current task definition: $currentRevision"
    Write-Host "Current image:           $currentImage"
    Write-Host "Task sizing:             $cpu CPU units / $memory MiB"
    Write-Host "Service tasks:           $runningCount running / $desiredCount desired"
    Write-Host "New image:               $newImage"
    Write-Host "Docker platform:         $platform"
    if ($SizingOnly) { Write-Host "Target task sizing:      $TaskCpu CPU units / $TaskMemory MiB" }
    if ($isDirty) { Write-Warning "Source tree is dirty ($($dirtyEntries.Count) entries)." }

    if (-not $Apply) {
        if ($SizingOnly) {
            Write-Host "Preview only: no image was built or pushed, and ECS was not changed."
            Write-Host "To register the requested sizing and roll out the task definition, rerun with -Apply."
        } else {
            Write-Host "Preview only: no image was built or pushed, and ECS was not changed."
            Write-Host "To build, push, and roll out this image, rerun with -Apply."
        }
        return
    }

    if (-not $SizingOnly) {
        $dockerAvailable = Get-Command docker -ErrorAction SilentlyContinue
        if (-not $dockerAvailable) { throw "Docker CLI was not found." }
        $script:DockerExe = $dockerAvailable.Source
        Invoke-DockerCommand -Arguments @("info") -Operation "Check Docker daemon" -Quiet

        Write-Host "Building enhanced production image..."
        Invoke-DockerCommand -Arguments @("build", "--platform", $platform, "--file", $dockerfilePath, "--tag", $newImage, $repoRoot) -Operation "Build Docker image"

        Write-Host "Logging in to ECR..."
        $ecrPassword = Invoke-AwsText -Arguments @("ecr", "get-login-password", "--region", $Region)
        Invoke-DockerCommand -Arguments @("login", "--username", "AWS", "--password-stdin", $registry) -Operation "ECR login" -InputText $ecrPassword

        Write-Host "Pushing image..."
        Invoke-DockerCommand -Arguments @("push", $newImage) -Operation "Push Docker image"
    } else {
        Write-Host "Sizing-only rollout: keeping the current application image."
    }

    $registerableFields = @(
        "family", "taskRoleArn", "executionRoleArn", "networkMode", "containerDefinitions",
        "volumes", "placementConstraints", "requiresCompatibilities", "cpu", "memory",
        "pidMode", "ipcMode", "proxyConfiguration", "inferenceAccelerators",
        "ephemeralStorage", "runtimePlatform", "enableFaultInjection"
    )
    $registerPayload = [ordered]@{}
    foreach ($field in $registerableFields) {
        $property = $taskDefinition.PSObject.Properties[$field]
        if ($property) { $registerPayload[$field] = $property.Value }
    }
    if ($SizingOnly) {
        $registerPayload.cpu = [string]$TaskCpu
        $registerPayload.memory = [string]$TaskMemory
    }
    $containerDefinitions = @()
    foreach ($container in $taskDefinition.containerDefinitions) {
        $containerCopy = $container | ConvertTo-Json -Depth 100 | ConvertFrom-Json
        if ($containerCopy.name -eq $ContainerName -and -not $SizingOnly) { $containerCopy.image = $newImage }
        $containerDefinitions += $containerCopy
    }
    $registerPayload.containerDefinitions = $containerDefinitions
    if ($taskDefinitionResponse.tags) { $registerPayload.tags = $taskDefinitionResponse.tags }

    $payloadPath = Join-Path ([IO.Path]::GetTempPath()) ("ecs-taskdef-" + [Guid]::NewGuid().ToString("N") + ".json")
    try {
        $payloadJson = $registerPayload | ConvertTo-Json -Depth 100
        [IO.File]::WriteAllText($payloadPath, $payloadJson, [Text.UTF8Encoding]::new($false))
        $registeredResponse = Invoke-AwsJson -Arguments @(
            "ecs", "register-task-definition", "--cli-input-json", "file://$payloadPath",
            "--region", $Region, "--output", "json"
        )
    }
    finally {
        Remove-Item -LiteralPath $payloadPath -Force -ErrorAction SilentlyContinue
    }

    $newTaskDefinitionArn = $registeredResponse.taskDefinition.taskDefinitionArn
    if (-not $newTaskDefinitionArn) { throw "ECS did not return the registered task definition ARN." }
    Write-Host "Registered task definition: $($registeredResponse.taskDefinition.family):$($registeredResponse.taskDefinition.revision)"
    Write-Host "Updating ECS service while preserving its existing desired count..."
    $null = Invoke-AwsJson -Arguments @(
        "ecs", "update-service", "--cluster", $Cluster, "--service", $Service,
        "--task-definition", $newTaskDefinitionArn, "--region", $Region, "--output", "json"
    )

    Write-Host "Waiting for ECS service stability..."
    $null = Invoke-AwsText -Arguments @("ecs", "wait", "services-stable", "--cluster", $Cluster, "--services", $Service, "--region", $Region)
    $finalService = (Invoke-AwsJson -Arguments @(
        "ecs", "describe-services", "--cluster", $Cluster, "--services", $Service,
        "--region", $Region, "--output", "json"
    )).services[0]
    if ($finalService.taskDefinition -ne $newTaskDefinitionArn) {
        throw "ECS became stable on an unexpected task definition. Inspect the service deployment and CloudWatch logs."
    }
    Write-Host "Deployment is stable: $($finalService.taskDefinition), $($finalService.runningCount)/$($finalService.desiredCount) tasks running."
    Write-Host "Previous task definition for rollback: $currentTaskDefinitionArn"
}
finally {
    if ($script:GeneratedCaBundlePath -and (Test-Path -LiteralPath $script:GeneratedCaBundlePath)) {
        Remove-Item -LiteralPath $script:GeneratedCaBundlePath -Force -ErrorAction SilentlyContinue
        Remove-Item Env:AWS_CA_BUNDLE -ErrorAction SilentlyContinue
    }
    Pop-Location
}
