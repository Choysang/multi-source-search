param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('fred', 'mastodon', 'sec', 'congress', 'youtube', 'discord')]
    [string] $Source,
    [switch] $Replace
)

$ErrorActionPreference = 'Stop'
$setting = switch ($Source) {
    'fred'     { @{ Name = 'FRED_API_KEY'; Prompt = 'FRED API key (hidden)' } }
    'mastodon' { @{ Name = 'MASTODON_ACCESS_TOKEN'; Prompt = 'Mastodon user access token (hidden)' } }
    'sec'      { @{ Name = 'SEC_EDGAR_USER_AGENT'; Prompt = 'SEC User-Agent: application name and contact email (hidden)' } }
    'congress' { @{ Name = 'CONGRESS_API_KEY'; Prompt = 'Congress.gov API key (hidden)' } }
    'youtube'  { @{ Name = 'YOUTUBE_API_KEY'; Prompt = 'YouTube Data API key (hidden)' } }
    'discord'  { @{ Name = 'DISCORD_BOT_TOKEN'; Prompt = 'Discord bot token (hidden)' } }
}

$existing = [Environment]::GetEnvironmentVariable($setting.Name, 'User')
if ($existing -and -not $Replace) {
    Write-Error "A user setting already exists for $($setting.Name). It was not changed; use -Replace only if you intend to replace it."
    exit 1
}

Write-Host 'The value will be stored in your Windows user environment (not encrypted by this script).'
if ($Source -eq 'sec') {
    Write-Host 'The contact email in this value is sent to the U.S. SEC when you use the SEC source.'
}
$secure = Read-Host -Prompt $setting.Prompt -AsSecureString
$pointer = [IntPtr]::Zero
$value = $null
try {
    if ($null -eq $secure -or $secure.Length -eq 0) { throw 'No value was entered; nothing was saved.' }
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    $value = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    if ($value -match '[\r\n]' -or $value.Length -gt 4096) { throw 'Invalid value; nothing was saved.' }
    if ($Source -eq 'fred' -and $value -cnotmatch '^[a-z0-9]{32}$') { throw 'FRED keys must contain 32 lowercase letters or digits; nothing was saved.' }
    if ($Source -eq 'sec' -and ($value -notmatch '\S+@\S+\.\S+' -or $value -notmatch '\s')) {
        throw 'SEC User-Agent needs an application name and a contact email; nothing was saved.'
    }
    [Environment]::SetEnvironmentVariable($setting.Name, $value, 'User')
    [Environment]::SetEnvironmentVariable($setting.Name, $value, 'Process')
    Write-Host "Saved $($setting.Name). Its value was not printed."
} catch {
    Write-Error 'Setup did not finish. Check the value format and whether the Windows user setting was saved.'
    exit 1
} finally {
    if ($pointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
    if ($null -ne $secure) { $secure.Dispose() }
    $value = $null
}
