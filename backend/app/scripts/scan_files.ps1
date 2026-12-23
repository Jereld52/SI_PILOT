param(
    [Parameter(Mandatory = $true)][string]$RootsJson,
    [Parameter(Mandatory = $true)][string]$Output,
    [string]$ProgressFile = "",
    [string]$BaselineFile = "",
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
$doCreators = ($env:SIPSCAN_OFFICE_CREATORS -eq "1")
$officeExtensions = @(".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm", ".doc", ".xls", ".ppt")
$officeMaxBytes = [long](20MB)
$hashFullMaxBytes = [long](256KB)
$hashSampleBytes = [long](16KB)
$parsed = 0
if ($env:SIPSCAN_OFFICE_MAX_MB -and [int]::TryParse($env:SIPSCAN_OFFICE_MAX_MB, [ref]$parsed) -and $parsed -gt 0) {
    $officeMaxBytes = [long]$parsed * 1MB
}
$parsed = 0
if ($env:SIPSCAN_HASH_FULL_MAX_MB -and [int]::TryParse($env:SIPSCAN_HASH_FULL_MAX_MB, [ref]$parsed) -and $parsed -gt 0) {
    $hashFullMaxBytes = [long]$parsed * 1MB
}
$parsed = 0
if ($env:SIPSCAN_HASH_SAMPLE_KB -and [int]::TryParse($env:SIPSCAN_HASH_SAMPLE_KB, [ref]$parsed) -and $parsed -gt 0) {
    $hashSampleBytes = [long]$parsed * 1KB
}
$utf8 = New-Object System.Text.UTF8Encoding($false)
$writer = New-Object System.IO.StreamWriter($Output, $false, $utf8)
$script:lastProgressAt = [datetime]::MinValue
$script:lastProgressPhase = ""
$script:lastProgressRoot = ""
$script:currentPath = ""
$baseline = @{}
if ($BaselineFile -and (Test-Path -LiteralPath $BaselineFile)) {
    foreach ($line in [System.IO.File]::ReadLines($BaselineFile, [System.Text.Encoding]::UTF8)) {
        if (-not $line) { continue }
        $parts = $line.Split([char]9)
        if ($parts.Count -lt 5) { continue }
        $key = ([string]$parts[0]).ToLowerInvariant()
        $creatorValue = if ($parts[3]) { [string]$parts[3] } else { $null }
        $hashValue = if ($parts[4]) { [string]$parts[4] } else { $null }
        $baseline[$key] = [pscustomobject]@{
            size = [long]$parts[1]
            modified = [string]$parts[2]
            creator = $creatorValue
            hash = $hashValue
        }
    }
}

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
            phase = $Phase; files = $Files; current = $script:currentPath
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

function Get-FileFingerprint([string]$Path, [long]$Size) {
    if ($Size -le $hashFullMaxBytes) {
        try {
            return (Get-FileHash -LiteralPath $Path -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
        }
        catch { return $null }
    }
    try {
        $sampleLength = [int][Math]::Min([long]$hashSampleBytes, $Size)
        $stream = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        try {
            $first = New-Object byte[] $sampleLength
            $readFirst = 0
            while ($readFirst -lt $sampleLength) {
                $n = $stream.Read($first, $readFirst, $sampleLength - $readFirst)
                if ($n -le 0) { break }
                $readFirst += $n
            }
            [void]$stream.Seek([Math]::Max([long]0, $Size - $sampleLength), [System.IO.SeekOrigin]::Begin)
            $last = New-Object byte[] $sampleLength
            $readLast = 0
            while ($readLast -lt $sampleLength) {
                $n = $stream.Read($last, $readLast, $sampleLength - $readLast)
                if ($n -le 0) { break }
                $readLast += $n
            }
            $sizeBytes = [System.Text.Encoding]::UTF8.GetBytes("$Size|")
            $combined = New-Object byte[] ($sizeBytes.Length + $readFirst + $readLast)
            [System.Buffer]::BlockCopy($sizeBytes, 0, $combined, 0, $sizeBytes.Length)
            if ($readFirst -gt 0) { [System.Buffer]::BlockCopy($first, 0, $combined, $sizeBytes.Length, $readFirst) }
            if ($readLast -gt 0) { [System.Buffer]::BlockCopy($last, 0, $combined, $sizeBytes.Length + $readFirst, $readLast) }
            $sha = [System.Security.Cryptography.SHA256]::Create()
            try {
                $hashBytes = $sha.ComputeHash($combined)
                return ([System.BitConverter]::ToString($hashBytes).Replace("-", "")).ToLowerInvariant()
            }
            finally { $sha.Dispose() }
        }
        finally { $stream.Dispose() }
    }
    catch { return $null }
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

$hasherAvailable = $false
try {
    Add-Type -Language CSharp -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

public static class SiPilotQuickHasher
{
    private static long _done = 0;
    private static string _current = "";
    private static DateTime _lastProgress = DateTime.MinValue;
    private static readonly object ProgressLock = new object();
    private static string _progressFile = "";
    private static string _progressRoot = "";
    private static int _rootIndex = 0;
    private static int _rootsTotal = 0;

    private static string JsonEscape(string value)
    {
        if (value == null) return "";
        return value.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", " ").Replace("\n", " ");
    }

    private static void WriteProgress(bool force)
    {
        if (string.IsNullOrEmpty(_progressFile)) return;
        DateTime now = DateTime.UtcNow;
        if (!force && (now - _lastProgress).TotalMilliseconds < 700) return;
        lock (ProgressLock)
        {
            if (!force && (DateTime.UtcNow - _lastProgress).TotalMilliseconds < 700) return;
            _lastProgress = DateTime.UtcNow;
            try
            {
                string payload = "{\"root\":\"" + JsonEscape(_progressRoot) + "\",\"root_index\":" + _rootIndex +
                    ",\"roots_total\":" + _rootsTotal + ",\"phase\":\"empreintes\",\"files\":" + Interlocked.Read(ref _done) +
                    ",\"current\":\"" + JsonEscape(_current) + "\"}";
                string temp = _progressFile + ".tmp";
                File.WriteAllText(temp, payload, new UTF8Encoding(false));
                if (File.Exists(_progressFile)) File.Delete(_progressFile);
                File.Move(temp, _progressFile);
            }
            catch { }
        }
    }

    private static void ReadExact(Stream stream, byte[] buffer, int count)
    {
        int offset = 0;
        while (offset < count)
        {
            int read = stream.Read(buffer, offset, count - offset);
            if (read <= 0) break;
            offset += read;
        }
    }

    private static string Fingerprint(string path, long size, long fullLimit, int sampleBytes)
    {
        try
        {
            using (FileStream stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete, 65536, FileOptions.None))
            {
                using (SHA256 sha = SHA256.Create())
                {
                    if (size <= fullLimit)
                    {
                        byte[] fullHash = sha.ComputeHash(stream);
                        return BitConverter.ToString(fullHash).Replace("-", "").ToLowerInvariant();
                    }
                    int sample = (int)Math.Min((long)sampleBytes, size);
                    byte[] first = new byte[sample];
                    ReadExact(stream, first, sample);
                    stream.Seek(Math.Max(0L, size - sample), SeekOrigin.Begin);
                    byte[] last = new byte[sample];
                    ReadExact(stream, last, sample);
                    byte[] sizeBytes = Encoding.UTF8.GetBytes(size.ToString() + "|");
                    byte[] combined = new byte[sizeBytes.Length + first.Length + last.Length];
                    Buffer.BlockCopy(sizeBytes, 0, combined, 0, sizeBytes.Length);
                    Buffer.BlockCopy(first, 0, combined, sizeBytes.Length, first.Length);
                    Buffer.BlockCopy(last, 0, combined, sizeBytes.Length + first.Length, last.Length);
                    byte[] sampleHash = sha.ComputeHash(combined);
                    return BitConverter.ToString(sampleHash).Replace("-", "").ToLowerInvariant();
                }
            }
        }
        catch { return null; }
    }

    public static string[] Compute(string[] paths, string[] logicalPaths, long[] sizes, long fullLimit, int sampleBytes, int threads, string progressFile, string progressRoot, int rootIndex, int rootsTotal)
    {
        _progressFile = progressFile ?? "";
        _progressRoot = progressRoot ?? "";
        _rootIndex = rootIndex;
        _rootsTotal = rootsTotal;
        _done = 0;
        _current = "";
        _lastProgress = DateTime.MinValue;
        string[] results = new string[paths.Length];
        ParallelOptions options = new ParallelOptions();
        options.MaxDegreeOfParallelism = Math.Max(1, threads);
        Parallel.For(0, paths.Length, options, delegate(int i)
        {
            _current = paths[i];
            string digest = Fingerprint(paths[i], sizes[i], fullLimit, sampleBytes);
            if (digest != null)
            {
                results[i] = "{\"type\":\"hash\",\"path\":\"" + JsonEscape(logicalPaths[i]) + "\",\"hash\":\"" + digest + "\"}";
            }
            Interlocked.Increment(ref _done);
            WriteProgress(false);
        });
        WriteProgress(true);
        List<string> output = new List<string>();
        for (int i = 0; i < results.Length; i++)
        {
            if (results[i] != null) output.Add(results[i]);
        }
        return output.ToArray();
    }
}
'@
    $hasherAvailable = $true
}
catch {
    $hasherAvailable = $false
}

try {
    $totalRoots = $roots.Count
    $rootIndex = 0
    foreach ($root in $roots) {
        $rootIndex += 1
        $label = [string]$root.label
        $rootPath = [string]$root.path
        $scanPath = if ($root.scan_path) { [string]$root.scan_path } else { $rootPath }
        $folderPrefix = ""
        if ($root.folder_prefix) {
            $folderPrefix = ([string]$root.folder_prefix).Trim('\').Replace('/', '\')
        }
        $mapping = $null
        $accessPath = $scanPath
        $kept = 0
        $bySize = New-Object 'System.Collections.Generic.Dictionary[long,object]'
        $sizePresence = New-Object 'System.Collections.Generic.Dictionary[long,int]'
        try {
            $mounted = Mount-SharedPath $scanPath
            $mapping = $mounted.Mapping
            $accessPath = $mounted.AccessPath
            Write-ProgressState $label $rootIndex $totalRoots "connexion" 0 -Force
            if (-not (Test-Path -LiteralPath $accessPath)) {
                throw "Chemin inaccessible : $scanPath"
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
                $script:currentPath = $fullDir
                $now = [datetime]::UtcNow
                if (($now - $lastProgress).TotalSeconds -ge 1) {
                    Write-ProgressState $label $rootIndex $totalRoots "enumeration" $kept
                    $lastProgress = $now
                }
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
                        $relativeFromScope = $full.Substring($prefix.Length).TrimStart('\')
                        if (-not $relativeFromScope) { continue }
                        $relative = if ($folderPrefix) { Join-Path $folderPrefix $relativeFromScope } else { $relativeFromScope }
                        if (Test-Excluded $relative) { continue }
                        $kept += 1
                        $script:currentPath = $full
                        $ext = ""
                        if ($fi.Extension) {
                            $ext = ([string]$fi.Extension).TrimStart('.').ToLowerInvariant()
                            if ($ext.Length -gt 30) { $ext = $ext.Substring(0, 30) }
                        }
                        $size = [long]$fi.Length
                        $modifiedIso = Format-Iso $fi.LastWriteTimeUtc
                        $logicalPath = Join-Path $rootPath $relative
                        $creator = $null
                        $inlineHash = $null
                        $reused = $false
                        if ($baseline.Count -gt 0) {
                            $base = $baseline[$logicalPath.ToLowerInvariant()]
                            if ($null -ne $base -and [long]$base.size -eq $size -and [string]$base.modified -eq $modifiedIso) {
                                $reused = $true
                                $creator = $base.creator
                                if ($doHash) { $inlineHash = $base.hash }
                            }
                        }
                        if ($doCreators -and -not $creator -and $ext -and $size -le $officeMaxBytes) {
                            $creator = Get-OfficeCreator $full (".$ext")
                        }
                        $folder = ""
                        $parent = Split-Path -Path $relative -Parent
                        if ($parent) { $folder = $parent }
                        Write-Line ([pscustomobject]@{
                            type = "file"
                            root_label = $label
                            root_path = $rootPath
                            path = $logicalPath
                            folder = $folder
                            name = [string]$fi.Name
                            extension = $ext
                            size = $size
                            modified_at = $modifiedIso
                            created_at = (Format-Iso $fi.CreationTimeUtc)
                            accessed_at = (Format-Iso $fi.LastAccessTimeUtc)
                            creator = $creator
                            hash = $inlineHash
                        })
                        if ($size -gt 0) {
                            if ($sizePresence.ContainsKey($size)) { $sizePresence[$size] += 1 }
                            else { $sizePresence[$size] = 1 }
                        }
                        $needsHashCandidate = (-not $reused) -or (-not $inlineHash)
                        if ($size -gt 0 -and $needsHashCandidate) {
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
                $groups = New-Object System.Collections.Generic.List[object]
                $hashTotal = 0
                foreach ($kv in $bySize.GetEnumerator()) {
                    $presence = 0
                    if ($sizePresence.ContainsKey($kv.Key)) { $presence = $sizePresence[$kv.Key] }
                    if ($presence -le 1) { continue }
                    $value = $kv.Value
                    $list = $null
                    if ($value -is [string]) {
                        $list = New-Object System.Collections.Generic.List[string]
                        $list.Add([string]$value)
                    }
                    else {
                        $list = [System.Collections.Generic.List[string]]$value
                    }
                    $groups.Add([pscustomobject]@{ size = [long]$kv.Key; paths = $list })
                    $hashTotal += $list.Count
                }
                if ($hashTotal -gt 0) {
                    Write-ProgressState $label $rootIndex $totalRoots "empreintes" 0 -Force
                    $hashPaths = New-Object System.Collections.Generic.List[string]
                    $hashLogicalPaths = New-Object System.Collections.Generic.List[string]
                    $hashSizes = New-Object System.Collections.Generic.List[long]
                    foreach ($group in $groups) {
                        $groupSize = [long]$group.size
                        foreach ($fullPath in $group.paths) {
                            $hashPaths.Add([string]$fullPath)
                            $hashSizes.Add($groupSize)
                            try {
                                $relative = ([string]$fullPath).Substring($prefix.Length).TrimStart('\')
                                if ($folderPrefix) { $relative = Join-Path $folderPrefix $relative }
                                $hashLogicalPaths.Add([string](Join-Path $rootPath $relative))
                            }
                            catch {
                                $hashLogicalPaths.Add([string]$fullPath)
                            }
                        }
                    }
                    if ($hasherAvailable) {
                        $hashThreads = 8
                        $parsedThreads = 0
                        if ($env:SIPSCAN_HASH_THREADS -and [int]::TryParse($env:SIPSCAN_HASH_THREADS, [ref]$parsedThreads) -and $parsedThreads -gt 0) {
                            $hashThreads = [Math]::Min(16, $parsedThreads)
                        }
                        $hashLines = [SiPilotQuickHasher]::Compute(
                            $hashPaths.ToArray(), $hashLogicalPaths.ToArray(), $hashSizes.ToArray(),
                            $hashFullMaxBytes, [int]$hashSampleBytes, $hashThreads,
                            $ProgressFile, $label, $rootIndex, $totalRoots
                        )
                        foreach ($hashLine in $hashLines) { $writer.WriteLine($hashLine) }
                        $hashed = $hashTotal
                    }
                    else {
                        $hashed = 0
                        $lastProgress = [datetime]::UtcNow
                        for ($index = 0; $index -lt $hashPaths.Count; $index++) {
                            $hashed += 1
                            $fullPath = $hashPaths[$index]
                            $script:currentPath = $fullPath
                            $digest = Get-FileFingerprint $fullPath $hashSizes[$index]
                            if ($digest) {
                                Write-Line @{
                                    type = "hash";
                                    path = $hashLogicalPaths[$index];
                                    hash = $digest
                                }
                            }
                            $now = [datetime]::UtcNow
                            if (($hashed % 10) -eq 0 -or ($now - $lastProgress).TotalSeconds -ge 1) {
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
