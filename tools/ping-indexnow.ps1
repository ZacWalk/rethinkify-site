#requires -Version 7.4
# Notifies IndexNow (Bing, Yandex, Seznam, Naver) that https://rethinkify.com/ has updated.
[CmdletBinding()]
param(
    [string[]]$Urls = @('https://rethinkify.com/')
)

$ErrorActionPreference = 'Stop'
$key = 'e477b1aab9d2d3e485cda5917331bd25'
$payload = @{
    host        = 'rethinkify.com'
    key         = $key
    keyLocation = "https://rethinkify.com/$key.txt"
    urlList     = $Urls
} | ConvertTo-Json

$response = Invoke-WebRequest -Uri 'https://api.indexnow.org/indexnow' `
    -Method Post -ContentType 'application/json; charset=utf-8' -Body $payload
Write-Host "IndexNow HTTP $($response.StatusCode) for $($Urls -join ', ')"
