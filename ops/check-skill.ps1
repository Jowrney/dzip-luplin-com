[CmdletBinding()]
param([string]$Base,[switch]$Benchmark)
$ErrorActionPreference='Stop'
$port=if ($env:DZIP_PORT) { [int]$env:DZIP_PORT } else { 18766 }
$localBase="http://127.0.0.1:$port"
if (-not $Base) { $Base=$localBase }
$publicBase=if ($env:DZIP_PUBLIC_BASE) { $env:DZIP_PUBLIC_BASE.TrimEnd('/') } else { 'https://dzip.luplin.com' }
$publicUri=[uri]$publicBase
if ($publicUri.Scheme -ne 'https' -or $publicUri.UserInfo -or $publicUri.AbsolutePath -ne '/' -or $publicUri.Query -or $publicUri.Fragment) { throw 'Expected a public HTTPS origin' }
if ($Base -notin @($localBase,$publicBase)) { throw 'Unexpected skill destination' }
$keyFile=if ($env:DZIP_DEPLOY_ROOT) { Join-Path $env:DZIP_DEPLOY_ROOT 'runtime\private\skill.dpapi' } else { $env:DZIP_SKILL_DPAPI }
$key=$env:DZIP_SKILL_KEY
if (-not $key -and $keyFile -and (Test-Path -LiteralPath $keyFile -PathType Leaf)) {
    Add-Type -AssemblyName System.Security
    $raw=[Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($keyFile),$null,[Security.Cryptography.DataProtectionScope]::LocalMachine)
    try { $key=[Text.Encoding]::ASCII.GetString($raw) } finally { [Array]::Clear($raw,0,$raw.Length) }
}
if (-not $key -or -not $env:DZIP_BOT_ID) { throw 'Configure the skill key and bot ID for this destination' }
$head=@{'X-Dzip-Skill-Key'=$key}
$userId='dzip-hostcheck-'+[guid]::NewGuid().ToString('n')
function Invoke-SkillCheck([string]$Query,$Extra=@{}){
    $body=@{bot=@{id=$env:DZIP_BOT_ID};userRequest=@{user=@{id=$userId};utterance=$Query};action=@{clientExtra=$Extra}}
    $watch=[Diagnostics.Stopwatch]::StartNew()
    $reply=Invoke-RestMethod -MaximumRedirection 0 -Method POST -Uri "$Base/kakao/skill" -Headers $head -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes(($body | ConvertTo-Json -Depth 8 -Compress))) -TimeoutSec 100
    $watch.Stop()
    if($reply.version -ne '2.0'){throw 'Kakao response version'}
    return @{reply=$reply;ms=[int]$watch.ElapsedMilliseconds}
}
try{
    $welcome=Invoke-SkillCheck '안녕하세요'
    $menu=Invoke-SkillCheck '서울 청년 매입임대'
    $one=$menu.reply.template.quickReplies[0]
    if($one.label -ne '1번 공고'){throw 'Unexpected menu'}
    $choice=Invoke-SkillCheck $one.messageText $one.extra
    $answer=Invoke-SkillCheck '청약 접수 시작과 마감 시각, 신청 방법은?'
    $text=$answer.reply.template.outputs[0].simpleText.text
    if($text -notmatch '5쪽' -or $text -notmatch '12월 14일' -or $text -notmatch 'LH청약플러스') {throw 'Grounded answer missing'}
    $repeats=@()
    if($Benchmark){
        for($i=0;$i -lt 3;$i++){
            $next=Invoke-SkillCheck '청약 접수 시작과 마감 시각, 신청 방법은?'
            if($next.reply.template.outputs[0].simpleText.text -ne $text){throw 'Repeated schedule answer changed'}
            $repeats+=$next.ms
        }
    }
    [void](Invoke-SkillCheck '처음부터')
    $out=[ordered]@{testedAt=(Get-Date).ToUniversalTime().ToString('o');welcomeMs=$welcome.ms;menuMs=$menu.ms;selectionMs=$choice.ms;answerMs=$answer.ms;answer=$text;welcome=$welcome.reply.template.outputs[0].simpleText.text}
    if($Benchmark){$out['repeatMs']=$repeats;$out['repeatMedianMs']=($repeats|Sort-Object)[1]}
    $out | ConvertTo-Json -Compress
}finally{$head.Clear()}
