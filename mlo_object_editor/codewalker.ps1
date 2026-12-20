# SPDX-FileCopyrightText: 2026 Brqxox
# SPDX-License-Identifier: GPL-3.0-or-later

[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('Export', 'Import')]
    [string] $Action,

    [Parameter(Mandatory)]
    [string] $CoreDirectory,

    [Parameter(Mandatory)]
    [string] $InputPath,

    [Parameter(Mandatory)]
    [string] $OutputPath,

    [string] $TextureDirectory,

    [string] $NamesDirectory,

    [switch] $Force
)

$ErrorActionPreference = 'Stop'

$core = (Get-Item -LiteralPath $CoreDirectory).FullName
$inputFile = Get-Item -LiteralPath $InputPath
$outputFile = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
if ($inputFile.PSIsContainer) {
    throw "The input must be a file: $InputPath"
}
if ([string]::Equals($inputFile.FullName, $outputFile, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'The input and output must be different files.'
}
if ((Test-Path -LiteralPath $outputFile -PathType Container) -or ((Test-Path -LiteralPath $outputFile) -and !$Force)) {
    throw "The output path already exists: $outputFile"
}

foreach ($assembly in @('SharpDX.dll', 'SharpDX.Mathematics.dll', 'CodeWalker.Core.dll')) {
    [void][Reflection.Assembly]::LoadFrom((Join-Path $core $assembly))
}

$assetTypes = @{
    '.ydr' = [CodeWalker.GameFiles.YdrFile]
    '.ybn' = [CodeWalker.GameFiles.YbnFile]
    '.ytd' = [CodeWalker.GameFiles.YtdFile]
    '.ymap' = [CodeWalker.GameFiles.YmapFile]
    '.ytyp' = [CodeWalker.GameFiles.YtypFile]
}

$assetName = $inputFile.Name
if ($Action -eq 'Import') {
    if ($inputFile.Extension -ne '.xml') {
        throw 'Import requires a CodeWalker .xml input named after its original asset, such as shell.ydr.xml.'
    }
    $assetName = $inputFile.BaseName
}
$extension = [IO.Path]::GetExtension($assetName).ToLowerInvariant()
if (!$assetTypes.ContainsKey($extension)) {
    throw "Unsupported asset type in $assetName. Supported types are .ydr, .ybn, .ytd, .ymap, and .ytyp."
}

$outputDirectory = [IO.Path]::GetDirectoryName($outputFile)
[void][IO.Directory]::CreateDirectory($outputDirectory)
if ($extension -in @('.ydr', '.ytd')) {
    if ($TextureDirectory) {
        $textures = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($TextureDirectory)
    } else {
        $textureParent = $outputDirectory
        if ($Action -eq 'Import') {
            $textureParent = $inputFile.DirectoryName
        }
        $textures = Join-Path $textureParent ([IO.Path]::GetFileNameWithoutExtension($assetName))
    }
}

[void][CodeWalker.GameFiles.JenkIndex]::Ensure([IO.Path]::GetFileNameWithoutExtension($assetName))
if ($NamesDirectory) {
    Get-ChildItem -LiteralPath $NamesDirectory -File -Recurse | ForEach-Object {
        [void][CodeWalker.GameFiles.JenkIndex]::Ensure($_.BaseName)
    }
}

$temporaryOutput = Join-Path $outputDirectory ('.' + [Guid]::NewGuid().ToString('N') + '.tmp')
try {
    if ($Action -eq 'Export') {
        $asset = $assetTypes[$extension]::new()
        $asset.Load([IO.File]::ReadAllBytes($inputFile.FullName))
        $asset.Name = $assetName
        $exportedName = ''
        if ($extension -in @('.ydr', '.ytd')) {
            $xml = [CodeWalker.GameFiles.MetaXml]::GetXml($asset, [ref] $exportedName, $textures)
        } else {
            $xml = [CodeWalker.GameFiles.MetaXml]::GetXml($asset, [ref] $exportedName)
        }
        if ([string]::IsNullOrWhiteSpace($xml)) {
            throw "CodeWalker did not produce XML for $assetName."
        }
        [IO.File]::WriteAllText($temporaryOutput, $xml)
    } else {
        $document = [Xml.XmlDocument]::new()
        $document.Load($inputFile.FullName)
        switch ($extension) {
            '.ydr' { $binary = [CodeWalker.GameFiles.XmlMeta]::GetYdrData($document, $textures) }
            '.ytd' { $binary = [CodeWalker.GameFiles.XmlMeta]::GetYtdData($document, $textures) }
            '.ybn' { $binary = [CodeWalker.GameFiles.XmlMeta]::GetYbnData($document) }
            default { $binary = [CodeWalker.GameFiles.XmlMeta]::GetRSCData($document) }
        }
        if (!$binary -or $binary.Length -lt 16) {
            throw "CodeWalker did not produce a binary resource for $assetName."
        }
        [IO.File]::WriteAllBytes($temporaryOutput, $binary)
    }

    Move-Item -LiteralPath $temporaryOutput -Destination $outputFile -Force:$Force
} finally {
    if (Test-Path -LiteralPath $temporaryOutput) {
        Remove-Item -LiteralPath $temporaryOutput
    }
}
