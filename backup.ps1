<#
สำรองฐานข้อมูลและรูป (NFR-4.9)
  .\backup.ps1                  เก็บใน backups\ ของโปรเจกต์
  .\backup.ps1 -To E:\backups   เก็บที่อื่น
เก็บชุดล่าสุดไว้ตามจำนวน -Keep ชุดที่เก่ากว่านั้นถูกลบ เว็บใช้งานต่อได้ระหว่างสำรอง
#>
param([string]$To = (Join-Path $PSScriptRoot 'backups'), [ValidateRange(1, 1000)][int]$Keep = 14)
$ErrorActionPreference = 'Stop'

function Assert-Native([string]$Step) { if ($LASTEXITCODE -ne 0) { throw "สำรองข้อมูลไม่สำเร็จ: $Step" } }

$clock = [Diagnostics.Stopwatch]::StartNew()
$To = [IO.Directory]::CreateDirectory($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($To)).FullName
Push-Location $PSScriptRoot
$partial = $null
try {
    docker compose up -d --wait db
    Assert-Native 'เปิดฐานข้อมูลไม่ได้ ตรวจว่าเปิด Docker Desktop แล้ว'

    # Invariant culture: a Thai Windows would write the year as 2569 and break the ordering.
    $name = [DateTime]::Now.ToString('yyyy-MM-dd_HHmmss', [Globalization.CultureInfo]::InvariantCulture)
    $partial = Join-Path $To "$name.partial"
    [void][IO.Directory]::CreateDirectory($partial)

    # The database goes first: pictures are never deleted, so every picture it names is still there afterwards.
    # One INSERT per row, so the number of lines is the number of rows.
    $dump = 'umask 077; f=/tmp/' + $name + '; trap ''rm -f $f $f.gz'' EXIT; ' +
        'MYSQL_PWD=$MYSQL_PASSWORD mysqldump -u $MYSQL_USER --single-transaction --no-tablespaces --set-gtid-purged=OFF ' +
        '--skip-extended-insert --no-autocommit --hex-blob --default-character-set=utf8mb4 --result-file=$f $MYSQL_DATABASE ' +
        '&& tail -n 1 $f | grep -q Dump.completed && gzip -k $f && cp $f.gz /tmp/backup.sql.gz ' +
        '&& sed -n ''s/^INSERT INTO .\([A-Za-z_]*\). .*/\1/p'' $f | sort | uniq -c'
    $counts = docker compose exec -T db sh -c $dump
    Assert-Native 'อ่านฐานข้อมูล'
    docker compose cp db:/tmp/backup.sql.gz (Join-Path $partial 'database.sql.gz')
    Assert-Native 'คัดลอกไฟล์ฐานข้อมูล'
    docker compose exec -T db rm -f /tmp/backup.sql.gz
    Assert-Native 'ลบไฟล์ชั่วคราว'

    # Only the picture folders. The first-staff key and other files in media stay out.
    docker compose run --rm --no-deps -T -v "${partial}:/backup" web sh -c 'cd media && mkdir -p posts claims && tar -cf /backup/pictures.tar posts claims'
    Assert-Native 'คัดลอกรูป'

    $rows = [ordered]@{}
    foreach ($line in $counts) { if ($line -match '^\s*(\d+)\s+(\S+)$') { $rows[$Matches[2]] = [int]$Matches[1] } }
    if (-not $rows.Contains('django_migrations')) { throw 'สำรองข้อมูลไม่สำเร็จ: ไฟล์ฐานข้อมูลไม่ครบ' }
    $files = [ordered]@{}
    foreach ($file in 'database.sql.gz', 'pictures.tar') {
        $files[$file] = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $partial $file)).Hash
    }
    # Written last, so a folder without a manifest is never a usable backup.
    [IO.File]::WriteAllText((Join-Path $partial 'manifest.json'), ([ordered]@{ rows = $rows; sha256 = $files } | ConvertTo-Json))
    $final = Join-Path $To $name
    Rename-Item -LiteralPath $partial -NewName $name
    $partial = $null

    Get-ChildItem -LiteralPath $To -Directory | Where-Object { $_.Name -match '^\d{4}-\d\d-\d\d_\d{6}$' } |
        Sort-Object Name -Descending | Select-Object -Skip $Keep |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -Confirm:$false }

    $size = (Get-ChildItem -LiteralPath $final | Measure-Object Length -Sum).Sum / 1MB
    Write-Host ('สำรองเสร็จใน {0:N0} วินาที ขนาด {1:N1} MB' -f $clock.Elapsed.TotalSeconds, $size)
    Write-Output $final
} finally {
    if ($partial -and (Test-Path -LiteralPath $partial)) { Remove-Item -LiteralPath $partial -Recurse -Force -Confirm:$false }
    Pop-Location
}
