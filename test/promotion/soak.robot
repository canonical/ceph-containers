*** Settings ***
Documentation    Exercise the multi-day suite without a cluster, GitHub or a reservation.
Library          SoakFixture.py
Library          OperatingSystem
Library          Process

*** Test Cases ***
Collection Preserves Partial Evidence And Final Reports After Failure
    Given A Week On Testflinger
    And A Runner With Reports
    ${copy}=    When Collect Results    active
    Then File Should Exist    ${copy}/round-1.jsonl
    And File Should Not Exist    ${copy}/credential.key
    And Directory Should Not Exist    ${copy}/src
    And File Should Not Exist    ${copy}/SHA256SUMS
    When Run Keyword And Expect Error    *non-zero exit status*    Collect Results    restarting
    ${original}=    Then Get File    ${copy}/rounds.jsonl
    And Should Be Equal    ${original}    first\n
    When Collect Results    failed
    Then File Should Exist    ${copy}/report.html
    And File Should Exist    ${copy}/runner.log
    ${rows}=    And Get File    ${copy}/rounds.jsonl
    And Should Be Equal    ${rows}    first\nsecond\n
    ${hashes}=    And Run Process    sha256sum    -c    SHA256SUMS    cwd=${copy}
    And Should Be Equal As Integers    ${hashes.rc}    0

Journal Rotation Keeps Earlier Diagnostics And Their Checksums
    Given A Week On Testflinger
    And A Runner With Reports
    ${copy}=    And Collect Results    active    journal=day one
    When Collect Results    active    journal=day one\nday two
    And Collect Results    active    journal=day one\nday two
    And Collect Results    inactive    journal=day two\nday seven
    ${saved}=    Then List Files In Directory    ${copy}    runner.*.log
    And Length Should Be    ${saved}    1
    ${early}=    And Get File    ${copy}/${saved}[0]
    ${latest}=    And Get File    ${copy}/runner.log
    And Should Be Equal    ${early}    day one\nday two\n
    And Should Be Equal    ${latest}    day two\nday seven\n
    ${hashes}=    And Run Process    sha256sum    -c    SHA256SUMS    cwd=${copy}
    And Should Be Equal As Integers    ${hashes.rc}    0
    And Should Contain    ${hashes.stdout}    ${saved}[0]

Three Releases Keep Separate Reports On One Reservation
    Given A Week On Testflinger
    And A Runner With Reports
    ${tentacle}=    When Collect Results    active    tentacle
    ${squid}=    And Collect Results    active    squid
    ${quincy}=    And Collect Results    active    quincy
    FOR    ${path}    ${line}    IN    ${tentacle}    tentacle    ${squid}    squid    ${quincy}    quincy
        ${sample}=    Then Get File    ${path}/round-1.jsonl
        And Should Be Equal    ${sample}    ${line}
    END

Each Ledger Updates Only Its Own Release Project
    FOR    ${line}    IN    tentacle    squid    quincy
        Given A Week On Testflinger    stalled
        ${rc}    ${events}    ${rows}=    And The Week Runs    ${line}
        ${path}    ${copy}=    When Fetch Board Results    ${line}
        Then Should Be Equal    ${path}    /var/lib/ceph-soak/${rows}[0][job]-${line}/rounds.jsonl
        ${ledger}=    And Get File    ${copy}
        And Should Contain    ${ledger}    ${rows}[0][attempt]
        ${ids}=    And Project Requests
        And Should Be Equal    ${ids}    ${{['id-' + $line] * (1 + 2 * len($rows))}}
    END

Shared Project IDs Are Rejected Before Reading The Ledger
    Given A Week On Testflinger
    ${result}=    When Run Process    ${{sys.executable}}    ${CURDIR}/../../scripts/soak_board.py
    ...    --tentacle-project    same    --squid-project    same    --quincy-project    separate
    ...    --job    12345678-1234-1234-1234-123456789abc    --line    squid    missing.jsonl
    Then Should Be Equal As Integers    ${result.rc}    2
    And Should Contain    ${result.stderr}    distinct project ID

Another Release On A Later Page Prevents All Project Writes
    Given A Week On Testflinger    foreign-project
    And The Week Runs    tentacle
    When Run Keyword And Expect Error    *already has squid soak results*    Fetch Board Results    tentacle
    ${ids}=    Then Project Requests
    And Should Be Equal    ${ids}    ${{['id-tentacle'] * 2}}
    ${cards}=    And Board Cards
    And Should Be Empty    ${cards}

Only The Active Testflinger Reservation Can Start A Soak
    Given A Week On Testflinger
    ${host}    ${expiry}=    When Check Lease    reserve    604800
    Then Should Be Equal    ${host}    ubuntu@192.0.2.1
    And Should Not Be Empty    ${expiry}

Host Maintenance Cannot Restart A Soak Or Replace Its Reports
    Given A Week On Testflinger
    ${options}=    When Soak Unit Options
    Then Should Contain    ${options}    --property=RefuseManualStop=yes
    And Should Contain    ${options}    --property=ConditionPathExists=!$dir/output.xml
    And Should Contain    ${options}    --property=ConditionPathExists=!$dir/rounds.jsonl
    And Should Contain    ${options}    --property=RuntimeMaxSec=$runtime

Unusable Reservations Cannot Start A Soak
    FOR    ${state}    ${seconds}    ${job}    IN
    ...    complete     604800    same
    ...    provision    604800    same
    ...    reserve      604800    other
    ...    reserve      -60       same
    ...    reserve      600       same
    ...    reserve      604801    same
        Given A Week On Testflinger
        ${failure}=    When Run Keyword And Expect Error    ValueError:*    Check Lease    ${state}    ${seconds}    ${job}
        Then Should Not Be Empty    ${failure}
    END

Each OSD Uses Its Own LXD Block Volume On One Pool
    Given A Week On Testflinger
    And Three VMs On One LXD Pool
    When Select OSD Disks
    ${volumes}=    Then Volume Commands
    ${osds}=    And OSD Commands
    And Length Should Be    ${volumes}    6
    And Length Should Be    ${osds}    3
    And Should Be True    ${{len({cmd[4] for cmd in $volumes}) == 3}}
    FOR    ${i}    IN RANGE    3
        ${create}    ${attach}=    Set Variable    ${{$volumes[2*$i]}}    ${{$volumes[2*$i+1]}}
        And Should Be Equal    ${{ $create[2:] }}    ${{ ('create','default',$create[4],'size=8GiB','--type','block') }}
        And Should Be Equal    ${{ $attach[2:] }}    ${{ ('attach','default',$create[4],$attach[5],'osd'+str($i)) }}
        And Should Be Equal    ${osds}[${i}]    ${{ ('orch','daemon','add','osd',$attach[5]+':/dev/sdc') }}
    END

An Unsafe Third Disk Stops All OSD Creation
    FOR    ${fault}    IN    duplicate    {"serial":"unknown"}    {"children":[{}]}
    ...    {"fstype":"ext4"}    {"mountpoint":"/"}    {"ro":true}    {"size":1024}
        Given A Week On Testflinger
        And Three VMs On One LXD Pool    ${fault}
        When Run Keyword And Expect Error    ValueError:*    Select OSD Disks
        ${osds}=    Then OSD Commands
        And Should Be Empty    ${osds}
    END

Quincy Uses The Shared Bridge Subnet Instead Of A Gateway Host Route
    Given A Week On Testflinger
    ${query}    ${file}    ${command}=    When Bootstrap Quincy    10.103.82.1/24    10.103.82.103
    Then Should Be Equal    ${query}[-1]    ipv4.address
    And Should Be Equal    ${file}[2]    [global]\npublic_network = 10.103.82.0/24\n
    And Should Be Equal    ${command}[-2]    --config
    And Should Be Equal    ${command}[-1]    ${file}[1]

Quincy Rejects A Public Network That Excludes Any Guest
    FOR    ${bridge}    ${third}    IN    10.103.82.1/32    10.103.82.103    10.103.82.1/24    10.103.83.103
        Given A Week On Testflinger
        ${error}=    When Run Keyword And Expect Error    ValueError:*    Bootstrap Quincy    ${bridge}    ${third}
        Then Should Contain    ${error}    Guest outside the LXD bridge subnet
    END

Only The Quincy Gateway With A Missing Driver Needs A New Kernel
    FOR    ${line}    ${node}    ${probe}    ${count}    IN
    ...    quincy      1    missing     1
    ...    quincy      0    missing     0
    ...    quincy      1    ${EMPTY}    0
    ...    tentacle    1    missing     0
        Given A Week On Testflinger
        ${scripts}    ${restarts}    ${drivers}=    When Prepare Gateway    ${line}    ${node}    ${probe}
        Then Length Should Be    ${scripts}    ${count}
        And Should Be Equal As Integers    ${restarts}    ${count}
        IF    $scripts    Should Contain    ${scripts}[0]    --no-install-recommends linux-image-virtual-hwe-22.04
        IF    $line == 'quincy' and $node == '1'
            And Should Be Equal    ${drivers}    ${{['target_core_user', 'iscsi_target_mod']}}
        END
    END

The Pinned Monitor Gets Its Database And Private Metadata Together
    Given A Week On Testflinger
    ${hooks}    ${original}=    When Run Monitor Hook    ${FALSE}
    ${hooks}    ${migrated}=    And Run Monitor Hook    ${TRUE}
    Then Should Be Equal As Integers    ${hooks}    3
    And Should Be Empty    ${original}
    And Should Be Equal    ${migrated}[:3]    ${{['-h', '--from=167:167', '64045:64045']}}
    And Should Be Equal    ${migrated}[3:]    ${{['store.db', 'store.db/data', 'kv_backend', 'min_mon_release', 'external_log_to', 'keyring']}}

An Invalid Backend Marker Stops The Monitor Before Startup
    Given A Week On Testflinger
    ${error}=    When Run Keyword And Expect Error    *non-zero exit status*    Run Monitor Hook    ${TRUE}    leveldb
    Then Should Contain    ${error}    kv_backend

One Migration Serves Every Round Of A Week
    FOR    ${line}    IN    tentacle    squid    quincy
        Given A Week On Testflinger
        ${rc}    ${events}    ${rows}=    When The Week Runs    ${line}
        ${cards}=    And Sync The Board    online    ${line}
        Then Should Be Equal As Integers    ${rc}    0
        And Should Be Equal    ${events}    ${{['deploy', 'migrate'] + ['io'] * 55 + ['cleanup']}}
        And Length Should Be    ${rows}    58
        And Length Should Be    ${cards}    58
        And Should Contain    ${cards}[-1][content][title]    ${line} · overall · PASS
        And Should Be True    ${{len({r['fsid'] for r in $rows}) == 1}}
        And Should Be Equal    ${rows}[0][running_digest]    ${{'sha256:' + 'a' * 64}}
        And Should Be True    ${{all(r['running_digest'] == r['digest'] for r in $rows[1:-1])}}
        And Should Be True    ${{all(r['cycles'] == 9000 and len(r['checks']) == 12 for r in $rows[2:-1])}}
    END

Quincy Signs The Payload Hash On Every S3 Request
    Given A Week On Testflinger
    ${requests}    ${payload}=    When Exercise Quincy S3
    Then Should Be Equal    ${payload}    original
    And Should Be True    ${{[r[0] for r in $requests] == ['PUT', 'PUT', 'GET', 'DELETE']}}
    And Should Contain    ${requests}[1][1]    content-type
    FOR    ${request}    IN    @{requests}
        And Should Contain    ${request}[1]    host
        And Should Contain    ${request}[1]    x-amz-date
        And Should Contain    ${request}[1]    x-amz-content-sha256
        And Should Be Equal    ${request}[2]    ${request}[3]
    END

Tentacle Keeps Live Daemon Data Out Of Guest UID Changes
    Given A Week On Testflinger    mixed-owners
    ${rc}    ${events}    ${rows}=    When The Week Runs    tentacle
    Then Should Be Equal As Integers    ${rc}    0
    And Should Be Equal    ${events}[1:4]    ${{[host+' usermod --home /nonexistent ceph' for host in 'abc']}}
    And Should Be Equal    ${events}[4]    migrate

Tentacle Restores Its Original Cipher Policy Before Workloads
    Given A Week On Testflinger    cipher-allowed
    ${rc}    ${events}    ${rows}=    When The Week Runs    tentacle
    Then Should Be Equal As Integers    ${rc}    0
    And Should Be Equal    ${events}[:4]    ${{['deploy', 'migrate', 'restored', 'io']}}
    And Should Be Equal    ${rows}[1][restored_auth_allowed_ciphers]    aes256k

Legacy Clients Or Unverified Cipher Changes Stop The Soak
    FOR    ${fault}    IN    cipher-legacy    cipher-mute    cipher-stale
        Given A Week On Testflinger    ${fault}
        ${rc}    ${events}    ${rows}=    When The Week Runs    tentacle
        Then Should Be Equal As Integers    ${rc}    1
        And Should Be Equal    ${rows}[1][status]    FAIL
        And Should Not Contain    ${events}    io
        IF    $fault != 'cipher-stale'    Should Not Contain    ${events}    restored
    END

An Incompatible Cephadm Library On The Third Guest Stops Migration
    Given A Week On Testflinger    old-library
    ${rc}    ${events}    ${rows}=    When The Week Runs    tentacle
    Then Should Be Equal As Integers    ${rc}    1
    And Should Be Equal    ${events}    ${{['deploy', 'probe-a', 'probe-b', 'probe-c', 'cleanup']}}
    And Should Be Equal    ${rows}[1][checks][Roll All Daemons To The ROCK]    FAIL
    And Should Be Equal    ${rows}[-1][overall]    FAIL

Migration Stops If The Cluster Changes Or A Service Disappears
    FOR    ${fault}    IN    fsid    missing    old-digest
        Given A Week On Testflinger    ${fault}
        ${rc}    ${events}    ${rows}=    When The Week Runs
        Then Should Be Equal As Integers    ${rc}    1
        And Should Be Equal    ${events}    ${{['deploy', 'migrate', 'cleanup']}}
        And Should Be Equal    ${rows}[1][phase]    migration
        And Should Be Equal    ${rows}[1][status]    FAIL
        And Should Be Equal    ${rows}[1][checks][Verify Migrated Cluster And Original Data]    FAIL
    END

The Migration Card Identifies A Service Still Running Upstream
    Given A Week On Testflinger    stalled
    ${rc}    ${events}    ${rows}=    And The Week Runs
    ${cards}=    When Sync The Board
    Then Should Be Equal As Integers    ${rc}    1
    And Should Be Equal    ${rows}[1][service_drift]    ${{['rgw']}}
    And Should Contain    ${cards}[1][content][body]    FAIL — Roll All Daemons To The ROCK
    And Should Contain    ${cards}[1][content][body]    rgw
    And Should Be Equal    ${cards}[1][fieldValueByName][optionId]    F

Later Success Cannot Hide Failed Workloads Or Incomplete I/O
    FOR    ${fault}    IN    nfs    short    missing-sample
        Given A Week On Testflinger    ${fault}
        ${rc}    ${events}    ${rows}=    When The Week Runs
        Then Should Be Equal As Integers    ${rc}    1
        And Should Be Equal    ${rows}[2][status]    FAIL
        And Should Be Equal    ${rows}[3][status]    PASS
        And Should Be Equal    ${rows}[2][fsid]    ${rows}[3][fsid]
        And Should Be Equal As Integers    ${rows}[-2][round]    55
    END

A Late Service Check Leaves Time For Teardown
    Given A Week On Testflinger    late
    ${rc}    ${events}    ${rows}=    When The Week Runs
    Then Should Be Equal As Integers    ${rc}    1
    And Should Be Equal As Integers    ${{ $events.count('io') }}    54
    And Should Be Equal    ${rows}[-2][status]    FAIL
    And Should Be Equal    ${rows}[-1][status]    PASS
    And Should Be Equal    ${rows}[-1][overall]    FAIL

A Teardown Failure Is Recorded Separately
    Given A Week On Testflinger    cleanup
    ${rc}    ${events}    ${rows}=    When The Week Runs
    Then Should Be Equal As Integers    ${rc}    1
    And Should Be Equal    ${rows}[-2][status]    PASS
    And Should Be Equal    ${rows}[-1][phase]    cleanup
    And Should Be Equal    ${rows}[-1][status]    FAIL

A Stop Between Deployment And Migration Reports The Failure
    Given A Week On Testflinger    stop-before-migration
    ${rc}    ${events}    ${rows}=    And The Week Runs
    ${cards}=    When Sync The Board
    Then Should Be Equal As Integers    ${rc}    1
    And Length Should Be    ${cards}    2
    And Should Contain    ${cards}[0][content][title]    upstream · PASS
    And Should Contain    ${cards}[1][content][title]    overall · FAIL

A Stop During The Round Write Preserves A Single Completed Round
    Given A Week On Testflinger    stop-at-fsync
    ${rc}    ${events}    ${rows}=    And The Week Runs
    ${cards}=    When Sync The Board
    Then Should Be Equal As Integers    ${rc}    1
    And Length Should Be    ${cards}    4
    And Should Contain    ${cards}[2][content][title]    round 1 · PASS
    And Should Contain    ${cards}[3][content][title]    overall · FAIL

Project Retries Repair Missing Status Without Duplicating Results
    Given A Week On Testflinger    nfs
    ${rc}    ${events}    ${rows}=    And The Week Runs
    When Run Keyword And Expect Error    *Status write interrupted*    Sync The Board    offline
    And Sync The Board
    ${cards}=    And Sync The Board
    Then Length Should Be    ${cards}    58
    And Should Contain    ${cards}[2][content][body]    ${rows}[2][digest]
    And Should Contain    ${cards}[2][content][title]    tentacle · round 1 · FAIL
    And Should Be Equal    ${cards}[2][fieldValueByName][optionId]    F
    And Should Be Equal    ${cards}[3][fieldValueByName][optionId]    P
    And Should Contain    ${cards}[-1][content][title]    overall · FAIL
    And Should Contain    ${cards}[-1][content][body]    Cleanup PASS
    And Should Be Equal    ${cards}[-1][fieldValueByName][optionId]    F

A Fresh Cluster Preserves The Failed Attempt On The Same Reservation
    Given A Week On Testflinger    stalled
    ${rc}    ${events}    ${first}=    And The Week Runs
    And Sync The Board
    ${rc}    ${events}    ${next}=    When A Fresh Cluster Runs On The Same Reservation
    And Sync The Board
    ${cards}=    And Sync The Board
    Then Should Be Equal    ${first}[0][job]    ${next}[0][job]
    And Should Not Be Equal    ${first}[0][attempt]    ${next}[0][attempt]
    And Length Should Be    ${cards}    61
    And Should End With    ${cards}[2][content][title]    ${first}[0][job]/${first}[0][attempt]
    And Should Be Equal    ${cards}[2][fieldValueByName][optionId]    F
    And Should End With    ${cards}[-1][content][title]    ${next}[0][job]/${next}[0][attempt]
    And Should Be Equal    ${cards}[-1][fieldValueByName][optionId]    P

A Mixed Attempt Ledger Cannot Create Cards
    Given A Week On Testflinger    stalled
    ${rc}    ${events}    ${rows}=    And The Week Runs
    And Evaluate    $rows[1].update(attempt=$rows[1]['fsid'])
    When Run Keyword And Expect Error    *unrelated soak results*    Sync The Board
    And Evaluate    $rows[1].pop('attempt')
    And Run Keyword And Expect Error    *unrelated soak results*    Sync The Board
    ${cards}=    Then Board Cards
    And Should Be Empty    ${cards}

Legacy Results Keep Their Original Card Keys On Replay
    Given A Week On Testflinger    stalled
    ${rc}    ${events}    ${rows}=    And The Week Runs
    And Evaluate    [r.pop('attempt') for r in $rows]
    When Sync The Board
    ${cards}=    And Sync The Board
    Then Length Should Be    ${cards}    3
    And Should End With    ${cards}[2][content][title]    · ${rows}[0][job]
    And Should Be Equal    ${cards}[2][fieldValueByName][optionId]    F

A Missing Round Prevents A Passing Board Report
    Given A Week On Testflinger
    ${rc}    ${events}    ${rows}=    And The Week Runs
    And Evaluate    $rows.pop(3)
    When Run Keyword And Expect Error    *contradicts*    Sync The Board
    ${cards}=    Then Board Cards
    And Should Be Empty    ${cards}

A Replay Cannot Change A Failed Round To Pass
    Given A Week On Testflinger    nfs
    ${rc}    ${events}    ${rows}=    And The Week Runs
    And Sync The Board
    And Evaluate    $rows[2]['checks'].update({'Verify NFS Data':'PASS'})
    And Evaluate    $rows[2].update(status='PASS')
    And Evaluate    $rows[-1].update(overall='PASS')
    When Run Keyword And Expect Error    *Conflicting evidence*    Sync The Board
    ${cards}=    Then Board Cards
    And Length Should Be    ${cards}    58
    And Should Be Equal    ${cards}[2][fieldValueByName][optionId]    F
    And Should Be Equal    ${cards}[-1][fieldValueByName][optionId]    F

Incomplete Evidence Cannot Create A Passing Card
    Given A Week On Testflinger
    ${rc}    ${events}    ${rows}=    And The Week Runs
    And Evaluate    $rows[2].update(seconds=1)
    When Run Keyword And Expect Error    *incomplete round*    Sync The Board
    And Evaluate    $rows[2].update(seconds=10800)
    And Evaluate    $rows[1]['checks'].clear()
    And Run Keyword And Expect Error    *incomplete migration*    Sync The Board
    ${cards}=    Then Board Cards
    And Should Be Empty    ${cards}

A Different Release Cannot Receive These Results
    Given A Week On Testflinger
    And The Week Runs
    When Run Keyword And Expect Error    *does not match*    Sync The Board    online    squid
    ${cards}=    Then Board Cards
    And Should Be Empty    ${cards}

The Last Workload Cannot Lose Persistent Service Data
    Given A Week On Testflinger    lost
    ${rc}    ${events}    ${rows}=    When The Week Runs
    Then Should Be Equal As Integers    ${rc}    1
    And Should Be Equal    ${rows}[-3][status]    PASS
    And Should Be Equal    ${rows}[-2][checks][Verify NFS Data]    FAIL
    And Should Be Equal    ${rows}[-1][overall]    FAIL

A Different Cluster After I/O Receives No Service Writes
    Given A Week On Testflinger    replaced
    ${rc}    ${events}    ${rows}=    When The Week Runs
    Then Should Be Equal As Integers    ${rc}    1
    And Should Be Equal    ${rows}[-2][checks][Verify Final Identity And Health]    FAIL
    And Should Not Contain    ${rows}[-2][checks]    Verify RBD Data
    And Should Be Equal    ${rows}[-1][overall]    FAIL
