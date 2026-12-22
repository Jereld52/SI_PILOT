param(
    [Parameter(Mandatory = $true)][string]$RootsJson,
    [Parameter(Mandatory = $true)][string]$Output,
    [string]$ProgressFile = "",
    [switch]$TestOnly
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
Add-Type -AssemblyName System.IO.Compression.FileSystem

$roots = @(Get-Content -LiteralPath $RootsJson -Raw -Encoding UTF8 | ConvertFrom-Json)
$username = [string]$env:SIPSCAN_USERNAME
$password = [string]$env:SIPSCAN_PASSWORD
$excludes = @()
if ($env:SIPSCAN_EXCLUDES) {
    $excludes = @($env:SIPSCAN_EXCLUDES.Split(';') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
}
$doHash = ($env:SIPSCAN_HASH -ne "0")
$officeExtensions = @(".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm", ".doc", ".xls", ".ppt")
$utf8 = New-Object System.Text.UTF8Encoding($false)
$writer = New-Object System.IO.StreamWriter($Output, $false, $utf8)

function Write-Line($Object) {
    $writer.WriteLine(($Object | ConvertTo-Json -Compress -Depth 3))
}

function Write-ProgressState([string]$Root, [int]$Index, [int]$Total, [string]$Phase, [long]$Files) {
    if (-not $ProgressFile) { return }
    try {
        $payload = @{
            root = $Root; root_index = $Index; roots_total = $Total;
            phase = $Phase; files = $Files
        } | ConvertTo-Json -Compress
        [System.IO.File]::WriteAllText($ProgressFile, $payload, $utf8)
    }
    catch { }
}

function Test-Excluded([string]$Relative) {
    if (-not $excludes.Count) { return $false }
    $parts = $Relative.Split('\')
    foreach ($part in $parts) {
        foreach ($pattern in $excludes) {
            if ($part -like $pattern) { return $true }
        }
    }
    return $false
}

function Get-OfficeCreator([string]$Path, [string]$Extension) {
    if ($officeExtensions -notcontains $Extension) { return $null }
    if ($Extension -notin @(".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm")) { return $null }
    try {
        $zip = [System.IO.Compression.ZipFile]::OpenRead($Path)
        try {
            $entry = $zip.GetEntry("docProps/core.xml")
            if ($null -eq $entry) { return $null }
            $stream = $entry.Open()
            try {
                $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
                $text = $reader.ReadToEnd()
                $reader.Dispose()
            }
            finally { $stream.Dispose() }
            $match = [regex]::Match($text, '<dc:creator[^>]*>(.*?)</dc:creator>', 'Singleline')
            if ($match.Success) {
                $value = [System.Net.WebUtility]::HtmlDecode($match.Groups[1].Value).Trim()
                if ($value) { return $value }
            }
        }
        finally { $zip.Dispose() }
    }
    catch { }
    return $null
}

function Find-FreeLetter {
    foreach ($letter in @('Z', 'Y', 'X', 'W', 'V', 'U', 'T', 'S', 'R', 'Q', 'P', 'O', 'N', 'M', 'L', 'K', 'J')) {
        if (-not (Test-Path -LiteralPath "${letter}:\")) { return $letter }
    }
    return $null
}

function Mount-SharedPath([string]$RootPath) {
    $result = @{ Mapping = $null; AccessPath = $RootPath }
    if (-not $username -or -not $RootPath.StartsWith("\\")) { return $result }
    $match = [regex]::Match($RootPath, '^(\\\\[^\\]+\\[^\\]+)(.*)$')
    if (-not $match.Success) { return $result }
    $share = $match.Groups[1].Value
    $rest = $match.Groups[2].Value
    $letter = Find-FreeLetter
    if (-not $letter) { throw "Aucune lettre de lecteur disponible pour monter le partage." }
    if (Get-Command New-SmbMapping -ErrorAction SilentlyContinue) {
        New-SmbMapping -LocalPath "${letter}:" -RemotePath $share -UserName $username -Password $password -Persistent $false -ErrorAction Stop | Out-Null
    }
    else {
        & net use "${letter}:" $share $password /user:$username /persistent:no | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Connexion au partage impossible : $share" }
    }
    $result.Mapping = "${letter}:"
    if ($rest) { $result.AccessPath = "${letter}:$rest" } else { $result.AccessPath = "${letter}:\" }
    return $result
}

function Format-Iso([datetime]$Value) {
    return $Value.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
}

try {
    $totalRoots = $roots.Count
    $rootIndex = 0
    foreach ($root in $roots) {
        $rootIndex += 1
        $label = [string]$root.label
        $rootPath = [string]$root.path
        $mapping = $null
        $accessPath = $rootPath
        $entries = New-Object System.Collections.Generic.List[object]
        try {
            $mounted = Mount-SharedPath $rootPath
            $mapping = $mounted.Mapping
            $accessPath = $mounted.AccessPath
            Write-ProgressState $label $rootIndex $totalRoots "connexion" 0
            if (-not (Test-Path -LiteralPath $accessPath)) {
                throw "Chemin inaccessible : $rootPath"
            }
            if ($TestOnly) {
                Write-Line @{
                    type = "root"; label = $label; path = $rootPath;
                    ok = $true; error = $null; files = 0
                }
                continue
            }
            Write-ProgressState $label $rootIndex $totalRoots "enumeration" 0
            $files = Get-ChildItem -LiteralPath $accessPath -Recurse -File -Force -ErrorAction SilentlyContinue
            $count = 0
            foreach ($file in $files) {
                $count += 1
                if (($count % 250) -eq 0) {
                    Write-ProgressState $label $rootIndex $totalRoots "enumeration" $count
                }
                $full = [string]$file.FullName
                $relative = $full.Substring($accessPath.Length).TrimStart('\')
                if (-not $relative) { continue }
                if (Test-Excluded $relative) { continue }
                $ext = ""
                if ($file.Extension) { $ext = ([string]$file.Extension).TrimStart('.').ToLowerInvariant() }
                $creator = $null
                if ($ext) { $creator = Get-OfficeCreator $full (".$ext") }
                $folder = ""
                $parent = Split-Path -Path $relative -Parent
                if ($parent) { $folder = $parent }
                $entries.Add([pscustomobject]@{
                    type = "file"
                    root_label = $label
                    root_path = $rootPath
                    path = (Join-Path $rootPath $relative)
                    folder = $folder
                    name = [string]$file.Name
                    extension = $ext
                    size = [long]$file.Length
                    modified_at = (Format-Iso $file.LastWriteTimeUtc)
                    created_at = (Format-Iso $file.CreationTimeUtc)
                    accessed_at = (Format-Iso $file.LastAccessTimeUtc)
                    creator = $creator
                    hash = $null
                })
            }

            if ($doHash -and $entries.Count -gt 0) {
                $bySize = @($entries | Group-Object -Property size | Where-Object { $_.Count -gt 1 -and [long]$_.Name -gt 0 })
                $hashTotal = 0
                foreach ($group in $bySize) { $hashTotal += $group.Count }
                $hashed = 0
                foreach ($group in $bySize) {
                    foreach ($item in $group.Group) {
                        $hashed += 1
                        if (($hashed % 25) -eq 0) {
                            Write-ProgressState $label $rootIndex $totalRoots "empreintes" $hashed
                        }
                        try {
                            $relative = ([string]$item.path).Substring($rootPath.Length).TrimStart('\')
                            $accessFile = Join-Path $accessPath $relative
                            $digest = (Get-FileHash -LiteralPath $accessFile -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
                            $item.hash = $digest
                        }
                        catch { $item.hash = $null }
                    }
                }
            }

            foreach ($item in $entries) { Write-Line $item }
            Write-Line @{
                type = "root"; label = $label; path = $rootPath; ok = $true;
                files = $entries.Count; error = $null
            }
        }
        catch {
            $message = [string]$_.Exception.Message
            Write-Line @{
                type = "root"; label = $label; path = $rootPath; ok = $false;
                files = 0; error = $message
            }
        }
        finally {
            if ($mapping) {
                try {
                    if (Get-Command Remove-SmbMapping -ErrorAction SilentlyContinue) {
                        Remove-SmbMapping -LocalPath $mapping -Force -ErrorAction SilentlyContinue | Out-Null
                    }
                    else {
                        & net use $mapping /delete /y | Out-Null
                    }
                }
                catch { }
            }
        }
    }
    Write-Line @{ type = "done" }
}
finally {
    $writer.Dispose()
}
