[CmdletBinding(DefaultParameterSetName = 'Horas')]
param(
    [Parameter(ParameterSetName = 'Horas')]
    [ValidateRange(1, 744)]
    [int]$CadaHoras = 12,

    [Parameter(ParameterSetName = 'Minutos', Mandatory)]
    [ValidateRange(1, 44640)]
    [int]$CadaMinutos,

    [switch]$Ejecutar,
    [switch]$DesdePortapapeles
)

$ErrorActionPreference = 'Stop'
$datos = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'RGBeauty'
$carpeta = Join-Path $datos 'Respaldos'
$credencial = Join-Path $datos 'postgres-render.dpapi'
$tarea = 'RG Beauty - Respaldo Render'
$python = Join-Path $PSScriptRoot 'env\render-admin\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Falta el entorno env\render-admin. Revisa la seccion de respaldos en README.md.'
}

$guardarCredencial = $false
if ($DesdePortapapeles) {
    $textoCopiado = Get-Clipboard -Raw
    if ([string]::IsNullOrWhiteSpace($textoCopiado)) { throw 'El portapapeles esta vacio.' }
    $urlProtegida = ConvertTo-SecureString -String $textoCopiado.Trim() -AsPlainText -Force
    $guardarCredencial = $true
} elseif (Test-Path -LiteralPath $credencial -PathType Leaf) {
    $urlProtegida = ConvertTo-SecureString -String (Get-Content -LiteralPath $credencial -Raw).Trim()
} elseif (-not $Ejecutar) {
    $urlProtegida = Read-Host 'Pega la External Database URL de Render' -AsSecureString
    $guardarCredencial = $true
} else {
    throw 'Falta la credencial de Render. Ejecuta el instalador desde PowerShell.'
}

$urlRender = $null
$valor = [Net.NetworkCredential]::new('', $urlProtegida).Password
if (-not [Uri]::TryCreate($valor, [UriKind]::Absolute, [ref]$urlRender) -or
    $urlRender.Scheme -notin @('postgres', 'postgresql') -or
    $urlRender.Host -notlike '*.render.com' -or
    -not $urlRender.UserInfo.Contains(':')) {
    throw 'Usa la External Database URL de tu base PostgreSQL en Render.'
}

$conexion = [UriBuilder]::new($urlRender)
$parametros = @($conexion.Query.TrimStart('?') -split '&' | Where-Object { $_ -and $_ -notmatch '^sslmode=' })
$conexion.Query = ($parametros + 'sslmode=require') -join '&'
$variables = @{
    DATABASE_URL = $conexion.Uri.AbsoluteUri
    DJANGO_SETTINGS_MODULE = 'rg_beauty.settings'
    DJANGO_ENV = 'production'
    DJANGO_SECRET_KEY = [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
    RENDER_EXTERNAL_HOSTNAME = 'rg-beauty.onrender.com'
    RENDER = 'false'
}

$anteriores = @{}
try {
    foreach ($nombre in $variables.Keys) {
        $anteriores[$nombre] = [Environment]::GetEnvironmentVariable($nombre, 'Process')
        [Environment]::SetEnvironmentVariable($nombre, $variables[$nombre], 'Process')
    }
    & $python (Join-Path $PSScriptRoot 'manage.py') respaldar_datos $carpeta
    if ($LASTEXITCODE -ne 0) { throw 'El respaldo no se pudo generar.' }
} finally {
    foreach ($nombre in $anteriores.Keys) {
        [Environment]::SetEnvironmentVariable($nombre, $anteriores[$nombre], 'Process')
    }
}

if ($guardarCredencial) {
    ConvertFrom-SecureString -SecureString $urlProtegida | Set-Content -LiteralPath $credencial -Encoding ascii
}

if ($Ejecutar) { return }

if ($PSCmdlet.ParameterSetName -eq 'Minutos') {
    $intervalo = New-TimeSpan -Minutes $CadaMinutos
    $frecuencia = "$CadaMinutos min"
} else {
    $intervalo = New-TimeSpan -Hours $CadaHoras
    $frecuencia = "$CadaHoras h"
}

$argumentos = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "{0}" -Ejecutar' -f $PSCommandPath
$powershell = Join-Path ([Environment]::SystemDirectory) 'WindowsPowerShell\v1.0\powershell.exe'
$accion = New-ScheduledTaskAction -Execute $powershell `
    -Argument $argumentos -WorkingDirectory $PSScriptRoot
$disparador = New-ScheduledTaskTrigger -Once -At (Get-Date).Add($intervalo) -RepetitionInterval $intervalo
$usuario = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $usuario -LogonType Interactive -RunLevel Limited
$ajustes = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName $tarea -Action $accion -Trigger $disparador `
    -Principal $principal -Settings $ajustes -Force | Out-Null
Write-Output "Tarea '$tarea' programada cada $frecuencia. Copias en $carpeta"
