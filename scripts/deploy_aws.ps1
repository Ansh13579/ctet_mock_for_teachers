[CmdletBinding()]
param(
    [ValidatePattern('^[a-zA-Z][a-zA-Z0-9-]{0,70}$')]
    [string]$StackName = 'abhyas-ctet-live',
    [ValidateSet('us-east-1', 'us-east-2', 'ap-southeast-2', 'eu-north-1')]
    [string]$Region,
    [string]$Profile = '',
    [string]$BudgetEmail = '',
    [string]$BuildRoot = '',
    [ValidateSet('amazon.nova-lite-v1:0', 'amazon.nova-pro-v1:0')]
    [string]$BedrockModelId,
    [switch]$EnableReadingDatabase,
    [switch]$DisableGeneration,
    [switch]$ReserveConcurrency,
    [switch]$NoReservedConcurrency,
    [switch]$SemanticSearch,
    [switch]$WheelBuild,
    [switch]$UsePreparedBuild,
    [switch]$PrepareOnly
)

$ErrorActionPreference = 'Stop'
$workspaceRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$buildPath = if ($BuildRoot) { [System.IO.Path]::GetFullPath($BuildRoot) } else { Join-Path $workspaceRoot 'build' }
$assetsPath = Join-Path $buildPath 'assets'
$samPath = Join-Path $buildPath 'sam'
$assetIndex = Join-Path $assetsPath 'index.sqlite3'
$samTemplate = Join-Path $samPath 'template.yaml'
$tempVariables = @{}
$pythonPath = Join-Path $workspaceRoot 'venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { $pythonPath = 'python' }

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE" }
}

Push-Location -LiteralPath $workspaceRoot
try {
    if ($BuildRoot) {
        if (-not ($WheelBuild -or $PrepareOnly -or $UsePreparedBuild)) { throw 'Use -WheelBuild with -BuildRoot.' }
        $buildTemp = Join-Path $buildPath 'temp'
        [System.IO.Directory]::CreateDirectory($buildTemp) | Out-Null
        foreach ($name in @('TEMP', 'TMP', 'TMPDIR')) {
            $tempVariables[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
            [Environment]::SetEnvironmentVariable($name, $buildTemp, 'Process')
        }
    }
    if ($PrepareOnly -or -not $UsePreparedBuild) {
        $prepareArguments = @('scripts/prepare_aws.py', '--build-root', $buildPath)
        if ($SemanticSearch) { $prepareArguments += '--semantic' }
        Invoke-Checked -Program $pythonPath -Arguments $prepareArguments
    }
    if ($PrepareOnly) {
        Write-Host "Prepared the deployment assets in $buildPath."
        return
    }

    foreach ($program in @('aws', 'sam')) {
        if (-not (Get-Command $program -ErrorAction SilentlyContinue)) {
            throw "Install $program and add it to PATH before deployment. See docs/AWS_DEPLOYMENT.md."
        }
    }
    if (-not $Region) {
        $profileQuery = @('configure', 'get', 'region')
        if ($Profile) { $profileQuery += @('--profile', $Profile) }
        $Region = (& aws @profileQuery | Out-String).Trim()
        if (-not $Region) { throw 'Supply the Region assigned to your AWS project with -Region.' }
    }
    if ($Region -notin @('us-east-1', 'us-east-2', 'ap-southeast-2', 'eu-north-1')) {
        throw "Regional Bedrock deployment is not configured for $Region."
    }
    $awsArguments = @('--region', $Region)
    $samArguments = @('--region', $Region)
    if ($Profile) {
        $awsArguments += @('--profile', $Profile)
        $samArguments += @('--profile', $Profile)
    }
    Invoke-Checked -Program 'aws' -Arguments (@('sts', 'get-caller-identity') + $awsArguments)
    if ($BedrockModelId) {
        Invoke-Checked -Program 'aws' -Arguments (@('bedrock', 'get-foundation-model',
            '--model-identifier', $BedrockModelId, '--query', 'modelDetails.modelId', '--output', 'text') + $awsArguments)
    }
    if ($EnableReadingDatabase -and -not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw 'Install uv to initialize the Aurora Related Reading cache.'
    }
    Invoke-Checked -Program 'sam' -Arguments @('validate', '--lint', '--template-file', 'infra/template.yaml', '--region', $Region)
    if (-not $UsePreparedBuild) {
        if ($WheelBuild) {
            Invoke-Checked -Program $pythonPath -Arguments @('scripts/build_lambda_wheels.py', '--build-root', $buildPath)
        } else {
            if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Install Docker or use -WheelBuild with uv.' }
            Invoke-Checked -Program 'sam' -Arguments @('build', '--use-container', '--template-file', 'infra/template.yaml', '--build-dir', $samPath)
        }
    }
    if (-not (Test-Path -LiteralPath $samTemplate -PathType Leaf)) { throw 'Build the Lambda package before deploying it.' }
    $generation = if ($DisableGeneration) { 'false' } else { 'true' }
    $indexManifest = Get-Content -LiteralPath (Join-Path $assetsPath 'index-manifest.json') -Raw | ConvertFrom-Json
    $reserveSetting = if ($ReserveConcurrency -and -not $NoReservedConcurrency) { 'true' } else { 'false' }
    $overrides = @("EnableGeneration=$generation", "LibrarySha256=$($indexManifest.sha256)", "ReserveFunctionConcurrency=$reserveSetting")
    $semanticSetting = if ($SemanticSearch) { 'true' } else { 'false' }
    $overrides += "EnableSemanticSearch=$semanticSetting"
    if ($BudgetEmail) { $overrides += "BudgetEmail=$BudgetEmail" }
    if ($BedrockModelId) { $overrides += "BedrockModelId=$BedrockModelId" }
    if ($EnableReadingDatabase) {
        Write-Host 'Preparing the Aurora Express Related Reading cache...'
        $initArguments = @('run', '--no-project', '--with', 'pg8000>=1.31,<2', '--with', 'boto3[crt]>=1.35,<2',
            '--with', 'certifi', 'python', 'scripts/init_reading_db.py', $StackName) + $awsArguments
        $readingDbJson = & uv @initArguments
        if ($LASTEXITCODE -ne 0) { throw 'Aurora Related Reading cache setup failed.' }
        $readingDb = ($readingDbJson -join "`n") | ConvertFrom-Json
        $overrides += @("ReadingDatabaseHost=$($readingDb.hostname)", "ReadingDatabaseResourceId=$($readingDb.resource_id)")
    }
    $deployArguments = @('deploy', '--template-file', $samTemplate,
        '--stack-name', $StackName, '--resolve-s3', '--capabilities', 'CAPABILITY_IAM',
        '--no-fail-on-empty-changeset', '--parameter-overrides') + $overrides + $samArguments
    Invoke-Checked -Program 'sam' -Arguments $deployArguments

    $descriptionArguments = @('cloudformation', 'describe-stacks', '--stack-name', $StackName, '--output', 'json') + $awsArguments
    $descriptionJson = & aws @descriptionArguments
    if ($LASTEXITCODE -ne 0) { throw 'Could not read deployment outputs.' }
    $description = ($descriptionJson -join "`n") | ConvertFrom-Json
    $outputs = @{}
    foreach ($item in $description.Stacks[0].Outputs) { $outputs[$item.OutputKey] = $item.OutputValue }
    foreach ($name in @('WebBucketName', 'AssetsBucketName', 'DistributionId', 'WebsiteUrl')) {
        if (-not $outputs[$name]) { throw "Missing stack output: $name" }
    }

    $readingAssets = Join-Path $assetsPath 'reading'
    if (Test-Path -LiteralPath $readingAssets) {
        Invoke-Checked -Program 'aws' -Arguments (@('s3', 'sync', $readingAssets,
            "s3://$($outputs['AssetsBucketName'])/reading/", '--exclude', '*', '--include', '*.pdf',
            '--content-type', 'application/pdf', '--only-show-errors') + $awsArguments)
    }
    Invoke-Checked -Program 'aws' -Arguments (@('s3', 'cp', $assetIndex,
        "s3://$($outputs['AssetsBucketName'])/library/index.sqlite3", '--content-type', 'application/vnd.sqlite3',
        '--metadata', "sha256=$($indexManifest.sha256)") + $awsArguments)
    $datasetAssets = Join-Path $assetsPath 'dataset'
    if (Test-Path -LiteralPath $datasetAssets) {
        Invoke-Checked -Program 'aws' -Arguments (@('s3', 'cp', $datasetAssets,
            "s3://$($outputs['AssetsBucketName'])/dataset/", '--recursive', '--cache-control', 'private,max-age=120') + $awsArguments)
    }
    if ($SemanticSearch) {
        Invoke-Checked -Program 'aws' -Arguments (@('s3', 'cp', (Join-Path $assetsPath 'embedding_model'),
            "s3://$($outputs['AssetsBucketName'])/embedding_model/", '--recursive') + $awsArguments)
    }
    Invoke-Checked -Program 'aws' -Arguments (@('s3', 'cp', 'web/index.html',
        "s3://$($outputs['WebBucketName'])/index.html", '--content-type', 'text/html; charset=utf-8',
        '--cache-control', 'no-cache') + $awsArguments)
    foreach ($name in @('app.js', 'dataset.js', 'learning.js', 'reading.js', 'i18n.js', 'styles.css')) {
        $contentType = if ($name.EndsWith('.css')) { 'text/css; charset=utf-8' } else { 'text/javascript; charset=utf-8' }
        Invoke-Checked -Program 'aws' -Arguments (@('s3', 'cp', "web/$name",
            "s3://$($outputs['WebBucketName'])/static/$name", '--content-type', $contentType,
            '--cache-control', 'public,max-age=300') + $awsArguments)
    }
    Invoke-Checked -Program 'aws' -Arguments (@('s3', 'cp', 'web/vendor',
        "s3://$($outputs['WebBucketName'])/static/vendor/", '--recursive',
        '--cache-control', 'public,max-age=86400') + $awsArguments)
    Invoke-Checked -Program 'aws' -Arguments (@('cloudfront', 'create-invalidation',
        '--distribution-id', $outputs['DistributionId'], '--paths', '/*') + $awsArguments)
    Write-Host "Website: $($outputs['WebsiteUrl'])"
    $pyqAssets = Join-Path $assetsPath 'pyq'
    if (Test-Path -LiteralPath $pyqAssets) {
        Write-Host 'Uploading previous-year papers to private storage...'
        Invoke-Checked -Program 'aws' -Arguments (@('s3', 'sync', $pyqAssets,
            "s3://$($outputs['AssetsBucketName'])/pyq/", '--exclude', '*', '--include', '*.pdf',
            '--content-type', 'application/pdf', '--cache-control', 'private,max-age=120', '--only-show-errors') + $awsArguments)
    }
    Write-Host 'Deployment does not automatically earn AWS activity rewards. Complete the exact Explore AWS tasks and verify their status.'
    Write-Host 'The stack retains student records and assets when deleted. Review the cleanup instructions before ending the pilot.'
}
finally {
    foreach ($entry in $tempVariables.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, 'Process')
    }
    Pop-Location
}
