param(
    [string]$ApiBase = 'http://127.0.0.1:7071/api'
)

$ErrorActionPreference = 'Stop'
$ApiBase = $ApiBase.TrimEnd('/')
$roomCode = $null
$hostPlayer = $null
$firstGuest = $null
$secondGuest = $null

function Assert-Condition([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw "FAIL: $Message" }
}

function Get-AuthHeader([string]$Token) {
    return @{ 'X-Player-Token' = $Token }
}

function Invoke-JsonPost([string]$Uri, [object]$Payload) {
    return Invoke-RestMethod -Method Post -Uri $Uri -ContentType 'application/json' `
        -Body (ConvertTo-Json -InputObject $Payload -Compress)
}

Write-Host 'Phase 1 live smoke test (development room: created and deleted)' -ForegroundColor Cyan
Write-Host "API: $ApiBase"
Write-Host 'Never use this script against a production or shared demonstration room.'

try {
    $hostPlayer = Invoke-JsonPost "$ApiBase/sessions" @{ player_name = 'P1Host'; max_players = 4 }
    $roomCode = $hostPlayer.session_code
    Assert-Condition ($roomCode -match '^[A-HJ-NP-Z2-9]{4}$') 'Room creation returned an invalid code'
    Write-Host '[1/6] Room created'

    # Deliberately use lowercase to check canonical room-code handling.
    $lowerCode = $roomCode.ToLowerInvariant()
    $firstGuest = Invoke-JsonPost "$ApiBase/sessions/$lowerCode/players" @{ player_name = 'P2GuestOne' }
    $secondGuest = Invoke-JsonPost "$ApiBase/sessions/$roomCode/players" @{ player_name = 'P2GuestTwo' }
    Assert-Condition ($firstGuest.player_id -ne $secondGuest.player_id) 'Player IDs must be distinct'
    Write-Host '[2/6] Two unique guests joined'

    $state = Invoke-RestMethod -Method Get -Uri "$ApiBase/sessions/$roomCode" `
        -Headers (Get-AuthHeader $firstGuest.player_token)
    Assert-Condition ($state.players.Count -eq 3) 'Room should contain host and two guests'
    Assert-Condition ($state.players[0].is_host -eq $true) 'Original host should own the room'
    Write-Host '[3/6] Authenticated roster retrieved'

    $ready = Invoke-RestMethod -Method Put -Uri "$ApiBase/sessions/$roomCode/players/me/ready" `
        -Headers (Get-AuthHeader $firstGuest.player_token) -ContentType 'application/json' `
        -Body '{"is_ready":true}'
    $updatedGuest = @($ready.players | Where-Object { $_.player_id -eq $firstGuest.player_id })[0]
    Assert-Condition ($updatedGuest.is_ready -eq $true) 'Readiness was not persisted'
    Write-Host '[4/6] Ready state persisted'

    Invoke-RestMethod -Method Delete -Uri "$ApiBase/sessions/$roomCode/players/me" `
        -Headers (Get-AuthHeader $hostPlayer.player_token) | Out-Null
    $remaining = Invoke-RestMethod -Method Get -Uri "$ApiBase/sessions/$roomCode" `
        -Headers (Get-AuthHeader $firstGuest.player_token)
    Assert-Condition ($remaining.players.Count -eq 2) 'Host departure should leave two guests'
    Assert-Condition ($remaining.players[0].player_id -eq $firstGuest.player_id -and
        $remaining.players[0].is_host -eq $true) 'Earliest guest did not inherit host'
    Write-Host '[5/6] Host transferred to earliest remaining guest'

    Invoke-RestMethod -Method Delete -Uri "$ApiBase/sessions/$roomCode/players/me" `
        -Headers (Get-AuthHeader $secondGuest.player_token) | Out-Null
    Invoke-RestMethod -Method Delete -Uri "$ApiBase/sessions/$roomCode/players/me" `
        -Headers (Get-AuthHeader $firstGuest.player_token) | Out-Null
    try {
        Invoke-RestMethod -Method Get -Uri "$ApiBase/sessions/$roomCode/status" | Out-Null
        throw 'FAIL: Expected HTTP 404 after final player left'
    }
    catch {
        $response = $_.Exception.Response
        if ($null -eq $response -or [int]$response.StatusCode -ne 404) { throw }
    }
    Write-Host '[6/6] Last player leaving deleted the temporary room'
    Write-Host 'PASS: Phase 1 player/lobby live smoke test completed.' -ForegroundColor Green
}
finally {
    if ($roomCode) {
        # Best effort cleanup on early failure; only delete using generated credentials.
        foreach ($player in @($hostPlayer, $firstGuest, $secondGuest)) {
            if ($null -ne $player -and $player.player_token) {
                try {
                    Invoke-RestMethod -Method Delete -Uri "$ApiBase/sessions/$roomCode/players/me" `
                        -Headers (Get-AuthHeader $player.player_token) | Out-Null
                }
                catch { }
            }
        }
    }
}
