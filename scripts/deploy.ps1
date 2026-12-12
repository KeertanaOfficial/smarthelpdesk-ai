<#
Builds the Docker image and pushes it to Amazon ECR.

All AWS settings come from .env (see .env.example), so switching accounts means
editing .env and running: aws configure --profile <AWS_PROFILE>

  .\scripts\deploy.ps1 -CheckOnly   # only confirm settings and account
  .\scripts\deploy.ps1              # check, build, push
#>
param([switch]$CheckOnly)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $root '.env'

function Stop-Deploy([string]$Message) {
    Write-Host "ERROR: $Message" -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $envFile)) { Stop-Deploy ".env not found. Copy .env.example to .env and fill it in." }

$config = @{}
foreach ($line in Get-Content $envFile) {
    if ($line -match '^\s*(AWS_PROFILE|AWS_REGION|AWS_ACCOUNT_ID|ECR_REPOSITORY)\s*=\s*(.*?)\s*$') {
        $config[$Matches[1]] = $Matches[2].Trim('"', "'")
    }
}
foreach ($name in 'AWS_PROFILE', 'AWS_REGION', 'AWS_ACCOUNT_ID', 'ECR_REPOSITORY') {
    if (-not $config[$name]) { Stop-Deploy "$name is missing from .env." }
}

$awsProfile = $config['AWS_PROFILE']
$region     = $config['AWS_REGION']
$account    = $config['AWS_ACCOUNT_ID']
$repository = $config['ECR_REPOSITORY']
if ($account -notmatch '^\d{12}$') { Stop-Deploy "AWS_ACCOUNT_ID must be 12 digits, without dashes." }

# Refuse to touch anything unless the profile belongs to the expected account.
$actual = aws sts get-caller-identity --profile $awsProfile --region $region --query Account --output text
if ($LASTEXITCODE -ne 0) { Stop-Deploy "Profile '$awsProfile' does not work. Run: aws configure --profile $awsProfile" }
if ($actual -ne $account) { Stop-Deploy "Profile '$awsProfile' is account $actual, but .env expects $account." }
Write-Host "OK: profile '$awsProfile' is account $account, region $region." -ForegroundColor Green
if ($CheckOnly) { exit 0 }

$registry = "$account.dkr.ecr.$region.amazonaws.com"
$image    = "$registry/${repository}:latest"

docker build -t $repository $root
if ($LASTEXITCODE -ne 0) { Stop-Deploy "Docker build failed. Is Docker Desktop running?" }

$found = aws ecr describe-repositories --profile $awsProfile --region $region --query "repositories[?repositoryName=='$repository'].repositoryName" --output text
if ($LASTEXITCODE -ne 0) { Stop-Deploy "Could not list ECR repositories. Check the IAM user's ECR permissions." }
if (-not $found) {
    aws ecr create-repository --repository-name $repository --profile $awsProfile --region $region --query repository.repositoryUri --output text
    if ($LASTEXITCODE -ne 0) { Stop-Deploy "Could not create ECR repository '$repository'." }
}

# Piped through cmd because Windows PowerShell can alter text piped between programs.
cmd /c "aws ecr get-login-password --profile $awsProfile --region $region | docker login --username AWS --password-stdin $registry"
if ($LASTEXITCODE -ne 0) { Stop-Deploy "Docker could not log in to ECR." }

docker tag $repository $image
if ($LASTEXITCODE -ne 0) { Stop-Deploy "Could not tag the image." }
docker push $image
if ($LASTEXITCODE -ne 0) { Stop-Deploy "Push to ECR failed." }

Write-Host "Pushed $image" -ForegroundColor Green
