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
    Then The Outcomes Should Be    PASS    FAIL    NOT RUN    ${False}

All Three Rook VMs Cache The Exact Candidate Images
    Given A New Candidate Runner
    ${image}    ${pulls}=    When Simulate Candidate Image Preload    squid
    Then Length Should Be    ${pulls}    6
    FOR    ${node}    IN    beta    beta-m02    beta-m03
        And Should Be True    ($node, "sudo docker pull " + $image) in $pulls
        And Should Be True    ($node, "sudo docker pull docker.io/rook/ceph:v1.19.11") in $pulls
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
        Then The Outcomes Should Be    PASS    FAIL    NOT RUN    ${False}
    END

A Dry Run Cannot Start Live Qualification
    Given A New Candidate Runner    dryrun
    When Run Keyword And Expect Error    *ROBOT_OPTIONS*    Simulate Cluster Sequence    stable
    Then The Outcomes Should Be    NOT RUN    NOT RUN    NOT RUN    ${False}

Passing Robot Reports Without Live Samples Cannot Qualify Candidate
    FOR    ${phase}    IN    rook    cephadm    upgrade
        Given A New Candidate Runner    missing-${phase}
        When Run Keyword And Expect Error    *samples.jsonl*    Simulate Cluster Sequence    stable
        Then The Evidence Is Missing For    ${phase}
    END

A Short Soak Or Evidence For Another Digest Cannot Qualify Candidate
    FOR    ${fault}    IN    short    other-image
        Given A New Candidate Runner    ${fault}
        When Run Keyword And Expect Error    *rook evidence*    Simulate Cluster Sequence
        Then The Outcomes Should Be    FAIL    NOT RUN    NOT RUN    ${False}
    END

Both Soaks And A Successful Upgrade Provide Live Evidence
    Given A New Candidate Runner
    When Simulate Cluster Sequence    stable
    Then The Outcomes Should Be    PASS    PASS    PASS    ${True}
    And Should Be Equal As Integers    ${record}[evidence][rook][samples]    37
    And Should Be Equal As Integers    ${record}[evidence][cephadm][elapsed]    10800
    And Should Be Equal As Integers    ${record}[evidence][rook][cycles]    9000
    And Should Be Equal As Integers    ${record}[evidence][cephadm][cycles]    9000
    And Should Be Equal As Integers    ${record}[evidence][upgrade][samples]    1
    And Should Be True    $record['evidence']['rook']['last'] < $record['evidence']['cephadm']['first']
    And Should Be True    $record['evidence']['cephadm']['last'] < $record['evidence']['upgrade']['first']

A Failed Rook Teardown Prevents Cephadm From Starting
    Given A New Candidate Runner    rook
    When Run Keyword And Expect Error    *teardown failed*    Simulate Cluster Sequence
    Then The Outcomes Should Be    FAIL    NOT RUN    NOT RUN    ${False}

An Upgrade Failure Cannot Become A Skip
    FOR    ${fault}    ${reason}    IN    upgrade    failed    lost-data    Data changed
        Given A New Candidate Runner    ${fault}
        When Run Keyword And Expect Error    *${reason}*    Simulate Cluster Sequence    stable
        Then The Outcomes Should Be    PASS    PASS    FAIL    ${False}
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

The Evidence Is Missing For
    [Arguments]    ${phase}
    Read Qualification
    Should Be Equal    ${record}[passed]    ${False}
    Should Be Equal    ${record}[results][${phase}]    FAIL

The Outcomes Should Be
    [Arguments]    ${rook}    ${cephadm}    ${upgrade}    ${passed}
    Read Qualification
    ${phases}=    Observed Phases
    ${expected}=    Create Dictionary    rook=${rook}    cephadm=${cephadm}    upgrade=${upgrade}
    Should Be Equal    ${phases}    ${{[k for k, v in $expected.items() if v != 'NOT RUN']}}
    Should Be Equal    ${record}[results]    ${expected}
    Should Be Equal    ${record}[passed]    ${passed}
