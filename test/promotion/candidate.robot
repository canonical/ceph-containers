*** Settings ***
Documentation    Exercise Candidate admission, soak faults and sequential cleanup without VMs.
Library          CandidateFixture.py
Library          OperatingSystem

*** Test Cases ***
A Beta Writer Retry Can Reuse Earlier Client Reports
    FOR    ${line}    IN    tentacle    squid    quincy
        Given A Published Beta    ${line}
        When Candidate Inputs Are Resolved
        Then Should Be Equal    ${pin}[line]    ${line}
        And Should Be Equal    ${pin}[publication][attempt]    3
        And Should Be Equal    ${pin}[qualification][reports][cephadm][attempt]    1
        And Should Be Equal    ${pin}[qualification][reports][rook][attempt]    2
        And Should Be Empty    ${pin}[stable]
        And Should Contain    ${pin}[skip_reason]    No same-series Stable
    END

Temporary GitHub Timeouts Preserve The Pinned Beta
    FOR    ${path}    ${fault}    IN
    ...    actions/runs/123/attempts/3    net/http: TLS handshake timeout
    ...    actions/artifacts/44/zip       net/http: TLS handshake timeout
    ...    actions/artifacts/33/zip       timeout
        Given A Published Beta    tentacle
        ${reads}=    And A GitHub Read Fails    ${path}    ${fault}    2
        When Candidate Inputs Are Resolved
        Then Length Should Be    ${reads}    3
        And Should Be Equal    ${pin}[publication_id]    44
        And Should Be Equal    ${pin}[image]    ${pin}[qualification][subject][image]
    END

Persistent Timeouts Or Invalid Evidence Stop Qualification
    FOR    ${fault}    ${count}    ${reason}    IN
    ...    net/http: TLS handshake timeout    3    TLS handshake timeout
    ...    HTTP 403                           1    HTTP 403
    ...    corrupt                            1    checksum mismatch
        Given A Published Beta    tentacle
        ${reads}=    And A GitHub Read Fails    actions/artifacts/44/zip    ${fault}    3
        When Rejection Is Tested    Resolve Candidate
        Then Should Be Equal    ${status}    FAIL
        And Should Contain    ${message}    ${reason}
        And Should Not Contain    ${message}    sig=private
        And Length Should Be    ${reads}    ${count}
    END

A Supported Stable Image Enables An Upgrade To The Pinned Beta
    Given A Published Beta    tentacle
    And Change Candidate Input    stable    20.2.3
    When Candidate Inputs Are Resolved
    Then Should Not Be Empty    ${pin}[stable]
    And Should Not Be Equal    ${pin}[stable]    ${pin}[image]
    And Should Be Empty    ${pin}[skip_reason]

Stable Already At Beta Requires Only The Direct Beta Soak
    Given A Published Beta    squid
    And Change Candidate Input    stable    same-digest
    When Candidate Inputs Are Resolved
    Then Should Be Empty    ${pin}[stable]
    And Should Contain    ${pin}[skip_reason]    Stable already has the Beta digest

Invalid Evidence Or A Failed Stable Lookup Cannot Qualify Candidate
    FOR    ${field}    ${value}    ${reason}    IN
    ...    status      in_progress    Beta run has not finished
    ...    writer      skipped        missing successful Beta writer
    ...    attempt     4              inconsistent Beta publication
    ...    expired     11             inconsistent artifact
    ...    expired     33             inconsistent artifact
    ...    beta        moved          current Beta tags
    ...    stable      19.2.3         same series
    ...    stable      20.2.5         no newer
    ...    lookup      unavailable    Stable lookup failed
        Given A Published Beta    tentacle
        And Change Candidate Input    ${field}    ${value}
        When Rejection Is Tested    Resolve Candidate
        Then Should Be Equal    ${status}    FAIL
        And Should Contain    ${message}    ${reason}
    END

Every Cycle Checks Both Versions And Frees Its Space
    Given A New Candidate Runner
    ${pool}=    When Exercise The Scratch Pool
    Then Should Be True    $pool.operations == ['create', 'read', 'overwrite', 'read', 'delete'] * 25
    And Should Be True    $pool.checked_at == (13, 1)
    And Should Be Equal As Integers    ${pool.peak}    65536
    And Should Be Empty    ${pool.data}

Lost Overwrites And Unverified Deletes Stop The Workload
    FOR    ${fault}    ${cause}    IN
    ...    stale       Bad overwrite readback
    ...    retained    to be absent
    ...    denied      stat denied
        Given A New Candidate Runner    ${fault}
        When Rejection Is Tested    Exercise The Scratch Pool
        Then Should Be Equal    ${status}    FAIL
        And Should Contain    ${message}    ${cause}
    END

The Backup Mirror Starts One Registry From The Same Manifest
    Given A Rate Limited Registry Mirror
    When Start Fixture Registry
    ${calls}=    Then Registry Commands
    And Should Be True    [action for action, _ in $calls] == ["pull", "pull", "run"]
    And Should Start With    ${calls}[0][1]    public.ecr.aws/docker/library/registry@sha256:
    And Should Start With    ${calls}[1][1]    mirror.gcr.io/library/registry@sha256:
    And Should Be True    len({image.split("@")[1] for _, image in $calls}) == 1
    And Should Be Equal    ${calls}[1][1]    ${calls}[2][1]

Two Failed Pulls Stop Setup Before The Registry Starts
    Given A Rate Limited Registry Mirror    both=${True}
    When Run Keyword And Expect Error    *HTTP 429*    Start Fixture Registry
    ${calls}=    Then Registry Commands
    And Should Be True    [action for action, _ in $calls] == ["pull", "pull"]

The Last Readback Covers Three Hours Of Verified I/O
    Given A New Candidate Runner
    When The Soak Is Simulated
    Then Should Be Equal As Integers    ${elapsed}    10800
    And Should Be Equal As Integers    ${samples}    37
    And Should Be Equal As Integers    ${completed}    9000
    ${probes}=    And Remaining Probes
    And Should Be Equal As Integers    ${probes}    2

Slow Cephadm Checkpoints Leave All Workload Batches Intact
    Given A New Candidate Runner    slow-checkpoint
    When Simulate Cluster Sequence
    Then The Outcomes Should Be    PASS    PASS    SKIP    ${True}
    And Should Be Equal As Integers    ${record}[evidence][cephadm][samples]    37
    And Should Be Equal As Integers    ${record}[evidence][cephadm][cycles]    9000

Cephadm Reuses One Pinned Client For The Entire Soak
    Given A New Candidate Runner    slow-client-startup
    When Simulate Cluster Sequence
    Then The Outcomes Should Be    PASS    PASS    SKIP    ${True}
    And Should Be Equal As Integers    ${record}[evidence][cephadm][cycles]    9000
    ${commands}=    And Cephadm Workload Commands
    And Should Be True    [command[2] for command in $commands] == ['run'] + ['exec'] * 360 + ['rm']
    And Should Contain    ${commands}[0]    ${record}[image]

An Unfinished Cephadm Checkpoint Stops The Soak Before The Next Checkpoint
    Given A New Candidate Runner    overdue-checkpoint
    When Run Keyword And Expect Error    *Checkpoint at 0s still running at 300s*    Simulate Cluster Sequence
    Then The Outcomes Should Be    PASS    FAIL    SKIP    ${False}

All Three Rook VMs Cache The Exact Candidate Images
    Given A New Candidate Runner
    ${image}    ${pulls}=    When Simulate Candidate Image Preload    squid
    Then Length Should Be    ${pulls}    6
    FOR    ${node}    IN    beta    beta-m02    beta-m03
        And Should Be True    ($node, "sudo docker pull " + $image) in $pulls
        And Should Be True    ($node, "sudo docker pull docker.io/rook/ceph:v1.19.11") in $pulls
    END

Quincy Retries Only The Timed Out Rook Pull And Keeps Each Attempt
    Given A New Candidate Runner    net/http: TLS handshake timeout
    ${image}    ${pulls}=    When Simulate Candidate Image Preload    quincy    2
    Then Length Should Be    ${pulls}    8
    FOR    ${node}    ${count}    IN    beta    3    beta-m02    1    beta-m03    1
        And Should Be True    $pulls.count(($node, "sudo docker pull " + $image)) == 1
        And Should Be True    $pulls.count(($node, "sudo docker pull docker.io/rook/ceph:v1.12.8")) == int($count)
    END
    ${first}=    And Get File    ${folder}/image-pull-beta-rook.log
    And Should Contain    ${first}    net/http: TLS handshake timeout
    And File Should Exist    ${folder}/image-pull-beta-rook-attempt-2.log
    ${last}=    And Get File    ${folder}/image-pull-beta-rook-attempt-3.log
    And Should Contain    ${last}    Pull complete

Persistent Timeouts Stop Preload And Permanent Failures Are Never Retried
    FOR    ${fault}    ${delays}    IN
    ...    net/http: TLS handshake timeout               ${{[5, 15]}}
    ...    unauthorized: authentication required        ${{[]}}
    ...    manifest unknown                             ${{[]}}
    ...    x509: certificate signed by unknown authority    ${{[]}}
        Given A New Candidate Runner    ${fault}
        When Run Keyword And Expect Error    *CalledProcessError*    Simulate Candidate Image Preload    quincy    4
        ${pulls}    ${waits}=    Then Preload Attempts
        And Should Be Equal    ${waits}    ${delays}
        And Should Be True    $pulls.count(("beta", "sudo docker pull docker.io/rook/ceph:v1.12.8")) == 1 + len($delays)
    END

Both Rook Workers Must Follow The Private Clock Before Deployment
    Given A New Candidate Runner
    When Check Rook Clocks    192.168.39.1    2    -9.2ms
    Then File Should Exist    ${folder}/clock-m02.txt
    And File Should Exist    ${folder}/clock-m03.txt
    FOR    ${source}    ${replies}    ${offset}    IN
    ...    192.168.39.2    2    +1ms
    ...    192.168.39.1    1    +1ms
    ...    192.168.39.1    2    -10ms
        Given A New Candidate Runner
        When Run Keyword And Expect Error    *m03 not synchronized*
        ...    Check Rook Clocks    ${source}    ${replies}    ${offset}
        Then File Should Exist    ${folder}/clock-m03.txt
    END

Monitor Clock Skew Stops The Soak And Records The Offset
    Given A New Candidate Runner
    When Rejection Is Tested    Inspect Skewed Rook
    Then Should Be Equal    ${status}    FAIL
    And Should Contain    ${message}    MON_CLOCK_SKEW
    ${offsets}=    Get File    ${folder}/time-sync-sample-300.json
    And Should Contain    ${offsets}    "skew": 0.08

Only A Fixed Rook Pool With Eight Placement Groups Is Ready
    Given A New Candidate Runner
    FOR    ${pg_num}    ${pgp_num}    ${mode}    IN
    ...    8            4             off
    ...    4            4             off
    ...    8            8             on
        And Rook Reports Pool Layout    ${pg_num}    ${pgp_num}    ${mode}
        When Rejection Is Tested    Check Candidate Pool Layout
        Then Should Be Equal    ${status}    FAIL
        And Should Contain    ${message}    Expected fixed PG layout
    END
    Given Rook Reports Pool Layout    8    8    off
    When Check Candidate Pool Layout
    ${layout}=    Then Get File    ${folder}/pool-placement-groups.json
    And Should Be True    ${{json.loads($layout) == dict(pg_num=8, pgp_num=8, pg_autoscale_mode="off")}}

Rook Checks Three Replicas For Every Freshly Read Object
    Given A New Candidate Runner
    When The Soak Is Simulated
    Then Each Sample Has Its Own Placement Check

Invalid Timing, Data, Image Or Placement Fails The Soak
    FOR    ${fault}    ${reason}    IN
    ...    corruption    Data changed
    ...    delay         Missed a complete sample
    ...    drift         Running digest changed
    ...    restart       Core daemons restarted
    ...    short-batch   Short I/O batch
    ...    under-load    HEALTH_WARN
    ...    peering       Unclean PGs
    ...    misplaced     Misplaced replicas
    ...    stale-map     Placement for a different object
        Given A New Candidate Runner    ${fault}
        When Rejection Is Tested    Simulate Soak
        Then Should Be Equal    ${status}    FAIL
        And Should Contain    ${message}    ${reason}
    END

Rook Runs First And Only The Upgrade Can Be Skipped
    Given A New Candidate Runner
    When Simulate Cluster Sequence
    Then The Outcomes Should Be    PASS    PASS    SKIP    ${True}
    And Should Not Contain    ${record}[evidence]    upgrade
    And Should Not Be Equal    ${record}[evidence][rook][fsid]    ${record}[evidence][cephadm][fsid]
    And Should Be Equal As Integers    ${record}[evidence][cephadm][samples]    37

Reused Or Inconsistent Samples Cannot Qualify A Second Cluster
    FOR    ${edit}    ${cause}    IN
    ...    copy-rook         Reused cluster
    ...    same-cluster      Reused cluster
    ...    wrong-client      Unexpected client
    ...    overlap           timestamp
    ...    missing-time      timestamp
    ...    repeat-time       timestamp
    ...    repeat-elapsed    Invalid elapsed time
    ...    repeat-object     repeated object
    ...    repeat-cycles     Unexpected cycles
        Given A New Candidate Runner
        When Run Keyword And Expect Error    *${cause}*cephadm evidence*    Simulate Cluster Sequence    edit=${edit}
        Then The Outcomes Should Be    PASS    FAIL    SKIP    ${False}
    END

A Dry Run Cannot Start Live Qualification
    Given A New Candidate Runner    dryrun
    When Run Keyword And Expect Error    *ROBOT_OPTIONS*    Simulate Cluster Sequence    stable
    Then The Outcomes Should Be    NOT RUN    NOT RUN    NOT RUN    ${False}

A Missing Stable Image Without A Skip Reason Cannot Start A Cluster
    Given A New Candidate Runner    missing-reason
    When Run Keyword And Expect Error    *Stable image or a skip reason*    Simulate Cluster Sequence
    Then The Outcomes Should Be    NOT RUN    NOT RUN    NOT RUN    ${False}

A Passing Rook Report Without Samples Cannot Start Cephadm
    Given A New Candidate Runner    missing-rook
    When Run Keyword And Expect Error    *Incomplete rook evidence*    Simulate Cluster Sequence    stable
    Then The Outcomes Should Be    FAIL    NOT RUN    NOT RUN    ${False}

An Upgrade Readback Alone Cannot Qualify The Cephadm Soak
    Given A New Candidate Runner    missing-cephadm
    When Run Keyword And Expect Error    *Incomplete cephadm evidence*    Simulate Cluster Sequence    stable
    Then The Outcomes Should Be    PASS    FAIL    PASS    ${False}

A Short Soak Or Evidence For Another Digest Cannot Qualify Candidate
    FOR    ${fault}    IN    short    other-image
        Given A New Candidate Runner    ${fault}
        When Run Keyword And Expect Error    *rook evidence*    Simulate Cluster Sequence
        Then The Outcomes Should Be    FAIL    NOT RUN    NOT RUN    ${False}
    END

The Upgraded Cluster Keeps Its Stable Data For The Full Beta Soak
    Given A New Candidate Runner
    When Simulate Cluster Sequence    stable
    Then The Outcomes Should Be    PASS    PASS    PASS    ${True}
    And Should Be Equal As Integers    ${record}[evidence][rook][samples]    37
    And Should Be Equal As Integers    ${record}[evidence][cephadm][elapsed]    10800
    And Should Be Equal As Integers    ${record}[evidence][rook][cycles]    9000
    And Should Be Equal As Integers    ${record}[evidence][cephadm][cycles]    9000
    And Should Be Equal As Integers    ${record}[evidence][upgrade][samples]    1
    And Should Be Equal As Integers    ${record}[evidence][upgrade][elapsed]    600
    And Should Be True    $record['evidence']['rook']['last'] < $record['evidence']['upgrade']['first']
    And Should Be True    $record['evidence']['upgrade']['last'] < $record['evidence']['cephadm']['first']
    And Should Be Equal    ${record}[evidence][upgrade][fsid]    ${record}[evidence][cephadm][fsid]
    And Should Be Equal    ${record}[evidence][upgrade][baseline]    ${record}[evidence][cephadm][baseline]

Missing Or Invalid Upgrade Evidence Blocks Qualification
    FOR    ${edit}    ${reason}    IN
    ...    missing-upgrade    Unexpected phase
    ...    wrong-source       Unexpected source
    ...    same-cluster       Reused cluster
    ...    overlap            timestamp
        Given A New Candidate Runner
        When Run Keyword And Expect Error    *${reason}*upgrade evidence*    Simulate Cluster Sequence    stable    ${edit}
        Then The Outcomes Should Be    PASS    NOT RUN    FAIL    ${False}
    END

The Soak Cannot Replace The Upgraded Cluster Or Its Data
    FOR    ${edit}    ${reason}    IN
    ...    new-fsid         lost the upgraded cluster
    ...    new-baseline     lost the upgraded cluster
    ...    repeat-time      timestamp
    ...    repeat-object    repeated object
        Given A New Candidate Runner
        When Run Keyword And Expect Error    *${reason}*    Simulate Cluster Sequence    stable    ${edit}
        Then The Outcomes Should Be    PASS    FAIL    PASS    ${False}
    END

Restarts Or Loss Of The Stable Object During The Beta Soak Fail Qualification
    FOR    ${fault}    ${reason}    IN
    ...    post-upgrade-restart    Core daemons restarted
    ...    late-data-loss          Data changed
        Given A New Candidate Runner    ${fault}
        When Run Keyword And Expect Error    *${reason}*    Simulate Cluster Sequence    stable
        Then The Outcomes Should Be    PASS    FAIL    PASS    ${False}
    END

A Failed Rook Teardown Prevents Cephadm From Starting
    Given A New Candidate Runner    rook
    When Run Keyword And Expect Error    *teardown failed*    Simulate Cluster Sequence
    Then The Outcomes Should Be    FAIL    NOT RUN    NOT RUN    ${False}

An Upgrade Failure Cannot Become A Skip
    FOR    ${fault}    ${reason}    IN    upgrade    failed    lost-data    Data changed
        Given A New Candidate Runner    ${fault}
        When Run Keyword And Expect Error    *${reason}*    Simulate Cluster Sequence    stable
        Then The Outcomes Should Be    PASS    NOT RUN    FAIL    ${False}
    END

*** Keywords ***
Candidate Inputs Are Resolved
    ${pin}=    Resolve Candidate
    VAR    ${pin}    ${pin}    scope=TEST

Rejection Is Tested
    [Arguments]    ${action}
    ${rc}    ${error}=    Run Keyword And Ignore Error    ${action}
    VAR    ${status}    ${rc}    scope=TEST
    VAR    ${message}    ${error}    scope=TEST

The Soak Is Simulated
    ${elapsed}    ${completed}=    Simulate Soak
    VAR    ${elapsed}    ${elapsed}    scope=TEST
    VAR    ${completed}    ${completed}    scope=TEST
    ${samples}=    Get File    ${folder}/samples.jsonl
    VAR    ${samples}    ${{len($samples.splitlines())}}    scope=TEST

Each Sample Has Its Own Placement Check
    ${raw}=    Get File    ${folder}/samples.jsonl
    ${rows}=    Evaluate    [json.loads(line) for line in $raw.splitlines()]    modules=json
    ${mapped}=    Mapped Rook Objects
    Length Should Be    ${mapped}    37
    Should Be Equal    ${mapped}    ${{[r["object"] for r in $rows]}}
    Should Be True    all(r["acting"] == [2, 0, 1] for r in $rows)

A New Candidate Runner
    [Arguments]    ${fault}=${EMPTY}
    ${dir}=    Evaluate    pathlib.Path(tempfile.mkdtemp(dir=$OUTPUT_DIR))    modules=pathlib,tempfile
    VAR    ${folder}    ${dir}    scope=TEST
    A Disposable Cluster    ${folder}    ${fault}

Read Qualification
    ${raw}=    Get File    ${folder}/qualification.json
    ${report}=    Evaluate    json.loads($raw)    modules=json
    VAR    ${record}    ${report}    scope=TEST

The Outcomes Should Be
    [Arguments]    ${rook}    ${cephadm}    ${upgrade}    ${passed}
    Read Qualification
    ${phases}=    Observed Phases
    ${expected}=    Create Dictionary    rook=${rook}    cephadm=${cephadm}    upgrade=${upgrade}
    IF    $rook == 'NOT RUN'
        Should Be Empty    ${phases}
    ELSE IF    $rook == 'FAIL'
        Should Be Equal    ${phases}    ${{['rook']}}
    ELSE
        Should Be Equal    ${phases}    ${{['rook', 'cephadm']}}
    END
    Should Be Equal    ${record}[results]    ${expected}
    Should Be Equal    ${record}[passed]    ${passed}
