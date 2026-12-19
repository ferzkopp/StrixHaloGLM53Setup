<#
.SYNOPSIS
Regenerates references/catalog.md for the vanta-modules Pi skill from the live VantaMCPd server.

.DESCRIPTION
Reads the vanta-http MCP URL from Pi's user mcp.json, lists the installed modules and writes one
compact line per module operation (execution mode, purpose and arguments). Run it again after
installing, updating or removing a module. Only read-only MCP tools are called.
#>
[CmdletBinding()]
param(
    [string]$McpConfig = (Join-Path $HOME '.pi\agent\mcp.json'),
    [string]$ServerName = 'vanta-http',
    [string]$OutFile = (Join-Path $PSScriptRoot '..\references\catalog.md'),
    # Pi appends this file to its system prompt. The script replaces only its own marked block.
    [string]$SystemPromptFile = (Join-Path $HOME '.pi\agent\APPEND_SYSTEM.md'),
    [switch]$SkipSystemPrompt
)

$ErrorActionPreference = 'Stop'

$config = Get-Content $McpConfig -Raw | ConvertFrom-Json
$url = $config.mcpServers.$ServerName.url
if (-not $url) { throw "No url for MCP server '$ServerName' in $McpConfig." }

$script:headers = @{ Accept = 'application/json, text/event-stream' }
$script:requestId = 0

function Invoke-Mcp([string]$Method, $Params) {
    $body = @{ jsonrpc = '2.0'; method = $Method }
    if ($Method -notlike 'notifications/*') { $script:requestId++; $body.id = $script:requestId }
    if ($null -ne $Params) { $body.params = $Params }
    $response = Invoke-WebRequest -UseBasicParsing -Method Post -Uri $url -ContentType 'application/json' `
        -Headers $script:headers -Body ($body | ConvertTo-Json -Depth 20 -Compress) -TimeoutSec 180
    $session = $response.Headers['Mcp-Session-Id']
    if ($session) { $script:headers['Mcp-Session-Id'] = @($session)[0] }
    $content = $response.Content
    if ($content -is [byte[]]) { $content = [Text.Encoding]::UTF8.GetString($content) }
    $json = ($content -split "`n" | Where-Object { $_ -like 'data:*' } | ForEach-Object { $_.Substring(5) }) -join ''
    if (-not $json) { $json = $content }
    if (-not $json) { return $null }
    $reply = $json | ConvertFrom-Json
    if ($reply.error) { throw "MCP $Method failed: $($reply.error.message)" }
    $reply.result
}

function Invoke-VantaTool([string]$Name, [hashtable]$Arguments) {
    $result = Invoke-Mcp 'tools/call' @{ name = $Name; arguments = $Arguments }
    $text = ($result.content | Where-Object type -eq 'text' | ForEach-Object text) -join "`n"
    if ($result.isError) { throw "$Name failed: $text" }
    $text | ConvertFrom-Json
}

function Get-FirstSentence([string]$Text) {
    if (-not $Text) { return '' }
    $flat = ($Text -replace '\s+', ' ').Trim()
    $match = [regex]::Match($flat, '^.+?[.!?](?=\s|$)')
    $sentence = if ($match.Success) { $match.Value } else { $flat }
    if ($sentence.Length -gt 180) { $sentence = $sentence.Substring(0, 177) + '...' }
    $sentence
}

function Format-Argument([string]$Name, $Schema, [string[]]$Required) {
    $type = if ($Schema.enum) { ($Schema.enum | ForEach-Object { "$_" }) -join '|' } elseif ($Schema.type) { "$($Schema.type)" } else { 'any' }
    if ($Schema.type -eq 'array' -and $Schema.items.type) { $type = "$($Schema.items.type)[]" }
    $text = "$Name$(if ($Required -contains $Name) { '*' }):$type"
    $min = if ($null -ne $Schema.minimum) { "$($Schema.minimum)" } else { '' }
    $max = if ($null -ne $Schema.maximum) { "$($Schema.maximum)" } else { '' }
    if ($min -or $max) { $text += "[$min..$max]" }
    $default = $Schema.default
    if ($null -ne $default -and $default -isnot [array] -and $default -isnot [pscustomobject]) { $text += "=$default" }
    $text
}

Invoke-Mcp 'initialize' @{
    protocolVersion = '2025-03-26'; capabilities = @{}
    clientInfo = @{ name = 'vanta-catalog'; version = '1.0' }
} | Out-Null
Invoke-Mcp 'notifications/initialized' $null | Out-Null

$modules = (Invoke-VantaTool 'cluster_list_modules' @{}).modules |
    Where-Object { $_.installedNodes -and @($_.installedNodes).Count -gt 0 } |
    Sort-Object id

$lines = [Collections.Generic.List[string]]::new()
$index = [Collections.Generic.List[string]]::new()
$lines.Add('# Installed Vanta module operations')
$lines.Add('')
$lines.Add("Generated $([DateTimeOffset]::UtcNow.ToString('yyyy-MM-dd HH:mm')) UTC by scripts/Update-VantaCatalog.ps1. Regenerate after module changes.")
$lines.Add('')
$lines.Add('Call: `cluster_call_module_tool {moduleId, toolName, arguments:{...}}`. `*` = required; `[min..max]`; `=default`.')
$lines.Add('Execution: immediate = foreground only; optional = may pass execution:"background"; required = must pass execution:"background", then poll cluster_get_job.')

foreach ($module in $modules) {
    $listing = Invoke-VantaTool 'cluster_list_module_tools' @{ moduleId = $module.id; includeSchemas = $true }
    $nodes = (@($module.installedNodes) | Sort-Object) -join ', '
    $deployment = if ($module.deployment.mode) { $module.deployment.mode } else { 'unknown' }
    $lines.Add('')
    $lines.Add("## $($module.id) v$($listing.version) ($deployment on $nodes)")
    $lines.Add('')
    $lines.Add((Get-FirstSentence $module.description))
    $lines.Add('')
    $operationIndex = foreach ($tool in ($listing.tools | Sort-Object name)) {
        $needed = @(@($tool.inputSchema.required) | Where-Object { $_ } | ForEach-Object { "$_*" })
        if ($tool.inputSchema.oneOf -or $tool.inputSchema.anyOf) { $needed = @('operation*') }
        if ($tool.execution -eq 'required') { $needed += 'background' }
        if ($needed.Count) { "$($tool.name)($($needed -join ','))" } else { $tool.name }
    }
    $index.Add("- $($module.id): $($operationIndex -join ', ')")
    foreach ($tool in ($listing.tools | Sort-Object name)) {
        $required = @($tool.inputSchema.required)
        $arguments = @()
        if ($tool.inputSchema.properties) {
            foreach ($property in $tool.inputSchema.properties.PSObject.Properties) {
                $arguments += Format-Argument $property.Name $property.Value $required
            }
        }
        $variants = @($tool.inputSchema.oneOf) + @($tool.inputSchema.anyOf) | Where-Object { $_ }
        if ($variants.Count) {
            # Variant schemas select an operation; list each with its other required arguments.
            $operations = foreach ($variant in $variants) {
                $operation = $variant.properties.operation.const
                $needed = @($variant.required | Where-Object { $_ -ne 'operation' } | ForEach-Object { "$_*" })
                $label = if ($operation) { $operation } elseif ($variant.title) { Get-FirstSentence $variant.title } else { 'variant' }
                if ($needed.Count) { "$label($($needed -join ','))" } else { $label }
            }
            $prefix = if ($variants[0].properties.operation) { 'operation* = ' } else { 'one of: ' }
            $arguments += $prefix + ($operations -join ' | ')
        }
        $argumentText = if ($arguments.Count) { $arguments -join ', ' } else { 'none' }
        $lines.Add("- ``$($tool.name)`` [$($tool.execution)] $(Get-FirstSentence $tool.description) Args: $argumentText")
    }
}

$directory = Split-Path -Parent $OutFile
New-Item -ItemType Directory -Force $directory | Out-Null
$target = Join-Path (Resolve-Path -LiteralPath $directory).Path (Split-Path -Leaf $OutFile)
[IO.File]::WriteAllLines($target, $lines, (New-Object System.Text.UTF8Encoding($false)))
$size = (Get-Item -LiteralPath $target).Length
Write-Output "Wrote $target ($($modules.Count) modules, $size bytes, about $([int]($size / 3.5)) tokens)."

if (-not $SkipSystemPrompt) {
    $begin = '<!-- vanta-modules:begin (generated by Update-VantaCatalog.ps1) -->'
    $end = '<!-- vanta-modules:end -->'
    $block = @(
        $begin
        '## Vanta cluster modules'
        ''
        'Run module work with `mcp__vanta_http__cluster_call_module_tool {moduleId, toolName, arguments}`.'
        'Use only these exact toolNames (`*` = required argument, `background` = pass execution:"background" and poll cluster_get_job).'
        'For optional arguments or object fields, read references/catalog.md of the vanta-modules skill or call cluster_list_module_tools {moduleId, toolName}; never call cluster_list_modules just to discover operations.'
        ''
    ) + $index + @($end)
    $existing = if (Test-Path -LiteralPath $SystemPromptFile) { [IO.File]::ReadAllText($SystemPromptFile) } else { '' }
    $pattern = [regex]::Escape('<!-- vanta-modules:begin') + '.*?' + [regex]::Escape($end)
    $blockText = $block -join "`n"
    $updated = if ([regex]::IsMatch($existing, $pattern, 'Singleline')) {
        [regex]::Replace($existing, $pattern, { param($m) $blockText }, 'Singleline')
    } elseif ($existing.Trim()) {
        $existing.TrimEnd() + "`n`n" + $blockText + "`n"
    } else {
        $blockText + "`n"
    }
    [IO.File]::WriteAllText($SystemPromptFile, $updated, (New-Object System.Text.UTF8Encoding($false)))
    Write-Output "Updated the vanta-modules block in $SystemPromptFile."
}
