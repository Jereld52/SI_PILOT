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
$script:lastProgressAt = [datetime]::MinValue
$script:lastProgressPhase = ""
$script:lastProgressRoot = ""

function Write-Line($Object) {
    $writer.WriteLine(($Object | ConvertTo-Json -Compress -Depth 3))
}

function Write-ProgressState([string]$Root, [int]$Index, [int]$Total, [string]$Phase, [long]$Files, [switch]$Force) {
    if (-not $ProgressFile) { return }
    $now = [datetime]::UtcNow
    if (-not $Force -and $Phase -eq $script:lastProgressPhase -and $Root -eq $script:lastProgressRoot -and ($now - $script:lastProgressAt).TotalMilliseconds -lt 1000) {
        return
    }
    $script:lastProgressAt = $now
    $script:lastProgressPhase = $Phase
    $script:lastProgressRoot = $Root
    try {
        $payload = @{
            root = $Root; root_index = $Index; roots_total = $Total;
            phase = $Phase; files = $Files
        } | ConvertTo-Json -Compress
        $temp = "$ProgressFile.tmp"
        [System.IO.File]::WriteAllText($temp, $payload, $utf8)
        Move-Item -LiteralPath $temp -Destination $ProgressFile -Force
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
        $kept = 0
        $bySize = New-Object 'System.Collections.Generic.Dictionary[long,object]'
        try {
            $mounted = Mount-SharedPath $rootPath
            $mapping = $mounted.Mapping
            $accessPath = $mounted.AccessPath
            Write-ProgressState $label $rootIndex $totalRoots "connexion" 0 -Force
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
            Write-ProgressState $label $rootIndex $totalRoots "enumeration" 0 -Force
            $prefix = $accessPath.TrimEnd('\')
            $stack = New-Object System.Collections.Generic.Stack[object]
            $stack.Push([pscustomobject]@{ Full = $accessPath; Rel = "" })
            $lastProgress = [datetime]::UtcNow
            while ($stack.Count -gt 0) {
                $current = $stack.Pop()
                $fullDir = [string]$current.Full
                $relDir = [string]$current.Rel
                try {
                    $dirInfo = New-Object System.IO.DirectoryInfo($fullDir)
                    foreach ($entry in $dirInfo.EnumerateFileSystemInfos()) {
                        if ($entry -is [System.IO.DirectoryInfo]) {
                            if (($entry.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
                            $childRel = if ($relDir) { Join-Path $relDir $entry.Name } else { $entry.Name }
                            if (Test-Excluded $childRel) { continue }
                            $stack.Push([pscustomobject]@{ Full = $entry.FullName; Rel = $childRel })
                            continue
                        }
                        $fi = [System.IO.FileInfo]$entry
                        $full = [string]$fi.FullName
                        $relative = $full.Substring($prefix.Length).TrimStart('\')
                        if (-not $relative) { continue }
                        if (Test-Excluded $relative) { continue }
                        $kept += 1
                        $ext = ""
                        if ($fi.Extension) { $ext = ([string]$fi.Extension).TrimStart('.').ToLowerInvariant() }
                        $creator = $null
                        if ($ext) { $creator = Get-OfficeCreator $full (".$ext") }
                        $folder = ""
                        $parent = Split-Path -Path $relative -Parent
                        if ($parent) { $folder = $parent }
                        Write-Line ([pscustomobject]@{
                            type = "file"
                            root_label = $label
                            root_path = $rootPath
                            path = (Join-Path $rootPath $relative)
                            folder = $folder
                            name = [string]$fi.Name
                            extension = $ext
                            size = [long]$fi.Length
                            modified_at = (Format-Iso $fi.LastWriteTimeUtc)
                            created_at = (Format-Iso $fi.CreationTimeUtc)
                            accessed_at = (Format-Iso $fi.LastAccessTimeUtc)
                            creator = $creator
                            hash = $null
                        })
                        $size = [long]$fi.Length
                        if ($size -gt 0) {
                            if ($bySize.ContainsKey($size)) {
                                $existing = $bySize[$size]
                                if ($existing -is [string]) {
                                    $list = New-Object System.Collections.Generic.List[string]
                                    $list.Add([string]$existing)
                                    $list.Add($full)
                                    $bySize[$size] = $list
                                }
                                else {
                                    ([System.Collections.Generic.List[string]]$existing).Add($full)
                                }
                            }
                            else {
                                $bySize[$size] = $full
                            }
                        }
                        $now = [datetime]::UtcNow
                        if (($kept % 50) -eq 0 -or ($now - $lastProgress).TotalSeconds -ge 1) {
                            Write-ProgressState $label $rootIndex $totalRoots "enumeration" $kept
                            $lastProgress = $now
                        }
                    }
                }
                catch {
                    # Dossier inaccessible ou erreur réseau ponctuelle : on poursuit le parcours.
                }
            }
            Write-ProgressState $label $rootIndex $totalRoots "enumeration" $kept -Force

            if ($doHash) {
                $groups = @($bySize.Values | Where-Object { $_ -isnot [string] })
                $hashTotal = 0
                foreach ($group in $groups) {
                    $hashTotal += ([System.Collections.Generic.List[string]]$group).Count
                }
                if ($hashTotal -gt 0) {
                    Write-ProgressState $label $rootIndex $totalRoots "empreintes" 0 -Force
                    $hashed = 0
                    $lastProgress = [datetime]::UtcNow
                    foreach ($group in $groups) {
                        foreach ($fullPath in ([System.Collections.Generic.List[string]]$group)) {
                            $hashed += 1
                            try {
                                $digest = (Get-FileHash -LiteralPath $fullPath -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
                                $relative = ([string]$fullPath).Substring($prefix.Length).TrimStart('\')
                                Write-Line @{
                                    type = "hash";
                                    path = (Join-Path $rootPath $relative);
                                    hash = $digest
                                }
                            }
                            catch { }
                            $now = [datetime]::UtcNow
                            if (($hashed % 25) -eq 0 -or ($now - $lastProgress).TotalSeconds -ge 1) {
                                Write-ProgressState $label $rootIndex $totalRoots "empreintes" $hashed
                                $lastProgress = $now
                            }
                        }
                    }
                    Write-ProgressState $label $rootIndex $totalRoots "empreintes" $hashed -Force
                }
            }

            Write-Line @{
                type = "root"; label = $label; path = $rootPath; ok = $true;
                files = $kept; error = $null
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
