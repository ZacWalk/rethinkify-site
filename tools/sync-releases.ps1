#requires -Version 7.4
# Writes web/releases.json, which the page's downloads and /ver read, from Rethinkify's
# GitHub releases: the latest published release, or the tag given. Supports either a
# rethinkify-release.json manifest (schema 1, matching ImageWalker) or direct Windows
# setup (.exe), portable (.zip), and Debian (.deb) release assets.
[CmdletBinding()]
param(
    [string]$Tag
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$repository = 'ZacWalk/rethinkify'

if (-not $Tag) {
    $published = gh release list --repo $repository --exclude-drafts --exclude-pre-releases --limit 50 `
        --json tagName,publishedAt | ConvertFrom-Json
    $latest = $published | Sort-Object publishedAt -Descending | Select-Object -First 1
    if (-not $latest) {
        throw "Rethinkify has no published GitHub releases yet."
    }
    $Tag = $latest.tagName
}

$releaseInfo = gh release view $Tag --repo $repository --json tagName,name,publishedAt,assets | ConvertFrom-Json
$assets = @{}
foreach ($asset in $releaseInfo.assets) {
    $assets[$asset.name] = $asset
}

$manifest = $null
if ($assets.ContainsKey('rethinkify-release.json')) {
    $folder = Join-Path ([IO.Path]::GetTempPath()) "rethinkify-release-$([guid]::NewGuid().ToString('N'))"
    try {
        gh release download $Tag --repo $repository --pattern rethinkify-release.json --dir $folder
        $manifest = Get-Content -LiteralPath (Join-Path $folder 'rethinkify-release.json') -Raw |
            ConvertFrom-Json -AsHashtable
        if ($manifest.schema -ne 1 -or $manifest.tag -ne $Tag) {
            throw "$Tag does not hold a valid schema 1 release manifest."
        }
        foreach ($name in $manifest.files.Keys) {
            if (-not $assets.ContainsKey($name) -or $assets[$name].size -ne $manifest.files[$name].bytes) {
                throw "$Tag lacks $name at the size its manifest gives."
            }
        }
    } finally {
        Remove-Item -LiteralPath $folder -Recurse -Force -ErrorAction SilentlyContinue
    }
} else {
    $files = [ordered]@{}
    foreach ($asset in ($releaseInfo.assets | Sort-Object name)) {
        if ($asset.name -match '\.(exe|zip|deb)$') {
            $entry = [ordered]@{ bytes = [int64]$asset.size }
            if ($asset.digest -and $asset.digest -match '^sha256:([0-9a-fA-F]{64})$') {
                $entry.sha256 = $Matches[1].ToLowerInvariant()
            }
            $files[$asset.name] = $entry
        }
    }
    if ($files.Count -eq 0) {
        throw "$Tag has no .exe, .zip, or .deb assets."
    }
    $version = $Tag -replace '^v', ''
    $manifest = [ordered]@{
        schema       = 1
        product      = 'rethinkify'
        name         = if ($releaseInfo.name) { $releaseInfo.name } else { "Rethinkify $version" }
        version      = $version
        tag          = $Tag
        published_at = $releaseInfo.publishedAt
        files        = $files
    }
}

$web = Join-Path (Split-Path $PSScriptRoot) 'web'
$payload = [ordered]@{ rethinkify = $manifest }
$payload | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $web 'releases.json') -Encoding utf8
Write-Host "Linked Rethinkify $Tag. Nothing was deployed."
