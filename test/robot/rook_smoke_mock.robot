*** Settings ***
Documentation    Replay the two CI phases against local registry and cluster command fixtures.
Library          OperatingSystem
Library          rook_command_fixture.py    AS    Fixture
Suite Setup      Create Fixture Workspace
Suite Teardown   Remove Directory    ${workspace}    recursive=True

*** Test Cases ***
Each Approved Release Passes Both Phases And Produces Evidence
    FOR    ${line}    IN    quincy    squid    tentacle
        Given a disposable command fixture for ${line}
        When the two Rook smoke phases run
        Then qualification succeeds with both Robot reports
        And preflight records the selected release and deployment versions
        And the evidence records both Kubernetes versions
        And the evidence identifies the available operator and its running version
        And the pinned collector found no local crash files
        And the evidence identifies the requested image in all five workloads
        IF    $line == 'tentacle'
            And File Should Exist    ${fixture}[root]/exporter.json
        ELSE
            And File Should Not Exist    ${fixture}[root]/exporter.json
        END
    END

Quincy Rolls Out A Workload That Appears After The First Lookup
    Given a disposable command fixture for quincy
    When the two Rook smoke phases run    delayed-deployment
    Then qualification succeeds with both Robot reports
    And File Should Exist    ${fixture}[root]/osd0-not-found
    And File Should Exist    ${fixture}[root]/rolled-out-rook-ceph-osd-0

An Absent Deployment Fails Qualification Before RADOS Writes
    Given a disposable command fixture for quincy
    When the two Rook smoke phases run    missing-deployment
    Then qualification fails with    deployment/rook-ceph-osd-0 not found
    And File Should Not Exist    ${fixture}[root]/rolled-out-rook-ceph-osd-0
    And the fixture contains no RADOS object

Client And Server Version Mismatches Fail Before Workload Rollouts
    FOR    ${fault}    ${reason}    ${field}    ${actual}    IN
    ...    client    Unexpected kubectl client version      clientVersion    v1.37.3
    ...    server    Unexpected Kubernetes server version    serverVersion    v1.28.15
        Given a disposable command fixture for quincy
        When the two Rook smoke phases run    ${fault}
        Then qualification fails with    ${reason}
        And Kubernetes version evidence records    ${field}    ${actual}
        And File Should Not Exist    ${fixture}[root]/rolled-out-rook-ceph-operator
        And the fixture contains no RADOS object
    END

An Ineligible Image Stops Qualification Before Cluster Setup
    FOR    ${fault}    ${reason}    IN
    ...    manifest    manifest bytes differ from the input digest
    ...    platform    expected a linux/amd64 manifest
    ...    release     expected tentacle Ceph
        Given a disposable command fixture for tentacle
        When the two Rook smoke phases run    ${fault}
        Then qualification fails with    ${reason}
        And the live phase never starts
    END

Deployment And Cluster Mismatches Prevent RADOS Writes
    FOR    ${fault}    ${reason}    IN
    ...    cluster      CephCluster does not request the pinned manifest
    ...    operator     Unexpected Rook operator image
    ...    operator-rollout          Rook operator rollout timed out
    ...    operator-unavailable      Rook operator has no available replica
    ...    no-collector              expected one Rook crash collector
    ...    wrong-collector           crash collector image mismatch
    ...    operator-running-image    rook-ceph-operator-fixture/rook-ceph-operator: expected
    ...    operator-version           Wrong running Rook operator version
    ...    operator-unready-pod        rook-ceph-operator-fixture/rook-ceph-operator is not running and ready
    ...    wrong-pod    rook-ceph-osd-3/osd: expected
    ...    daemon-restarted    rook-ceph-osd-2/osd restarted
    ...    osd          Expected two OSDs for num_up_osds
    ...    version      Wrong running Ceph version
    ...    missing-osd-report    Incomplete or inconsistent osd version report
    ...    mixed-build           Incomplete or inconsistent osd version report
    ...    wrong-total           Incomplete or inconsistent overall version report
        Given a disposable command fixture for squid
        When the two Rook smoke phases run    ${fault}
        Then qualification fails with    ${reason}
        And the fixture contains no RADOS object
    END

Only The Fixture CephX Health Mutes Pass Qualification
    Given a disposable command fixture for tentacle
    When the two Rook smoke phases run    muted-auth
    Then qualification succeeds with both Robot reports
    And the Ceph health evidence contains    before-io    AUTH_INSECURE_KEYS_ALLOWED
    And the Ceph health evidence contains    after-io    AUTH_INSECURE_KEYS_ALLOWED

Unexpected Mutes And Active CephX Warnings Prevent RADOS Writes
    FOR    ${fault}    ${reason}    IN
    ...    unexpected-mute    Unexpected Ceph health mutes: OSD_NEARFULL
    ...    unmuted-auth        Unexpected Ceph health HEALTH_WARN: AUTH_INSECURE_KEYS_ALLOWED
        Given a disposable command fixture for tentacle
        When the two Rook smoke phases run    ${fault}
        Then qualification fails with    ${reason}
        And the fixture contains no RADOS object
    END

Expected PG Recovery Clears Before And After RADOS I/O
    Given a disposable command fixture for squid
    When the two Rook smoke phases run    recovery
    Then qualification succeeds with both Robot reports
    And the health poll observed recovery clear    before-io
    And the health poll observed recovery clear    after-io

Persistent And Unexpected Health Warnings Prevent RADOS Writes
    FOR    ${fault}    ${check}    ${reason}    IN
    ...    persistent-recovery-before-io    PG_DEGRADED    Ceph health has not converged
    ...    nearfull-before-io    OSD_NEARFULL    Unexpected Ceph health HEALTH_WARN
        Given a disposable command fixture for squid
        When the two Rook smoke phases run    ${fault}
        Then qualification fails with    ${reason}
        And the Ceph health evidence contains    before-io    ${check}
        And the fixture contains no RADOS object
    END

Persistent And Unexpected Health Warnings Fail After Successful RADOS Readback
    FOR    ${fault}    ${check}    ${reason}    IN
    ...    persistent-recovery-after-io    PG_DEGRADED    Ceph health has not converged
    ...    nearfull-after-io    OSD_NEARFULL    Unexpected Ceph health HEALTH_WARN
        Given a disposable command fixture for squid
        When the two Rook smoke phases run    ${fault}
        Then qualification fails with    ${reason}
        And the Ceph health evidence contains    after-io    ${check}
        And the fixture contains one RADOS object
        And File Should Exist    ${fixture}[root]/rados-readback
    END

Daemon And Module Crashes Fail Despite A Healthy Overall Status
    FOR    ${phase}    IN    before-io    after-io
        Given a disposable command fixture for tentacle
        When the two Rook smoke phases run    module-crash-${phase}
        Then qualification fails with    RECENT_MGR_MODULE_CRASH
        And the Ceph health evidence contains    ${phase}    RECENT_MGR_MODULE_CRASH
        Given a disposable command fixture for tentacle
        When the two Rook smoke phases run    crash-report-${phase}
        Then qualification fails with    Ceph recorded daemon or module crashes
        And the crash evidence contains the daemon crash summary    ${phase}
    END

Local Crash Files Fail Qualification Even When The Cluster List Is Empty
    FOR    ${phase}    IN    before-io    after-io
        Given a disposable command fixture for tentacle
        When the two Rook smoke phases run    local-crash-${phase}
        Then qualification fails with    Found 1 local Ceph crash files
        And File Should Exist    ${fixture}[root]/crash-collector-${phase}.json
    END

Tentacle Rejects A Broken Exporter Even When RADOS Passed
    FOR    ${fault}    ${reason}    IN
    ...    exporter-absent    expected one Rook exporter
    ...    exporter-down      ceph-exporter is not running and ready
    ...    exporter-image     exporter image mismatch
    ...    exporter-metric    The exporter did not report osd.1 up
    ...    exporter-missing-gauge    Missing exporter gauge for osd.1
        Given a disposable command fixture for tentacle
        When the two Rook smoke phases run    ${fault}
        Then qualification fails with    ${reason}
        And File Should Exist    ${fixture}[root]/rados-readback
    END

Squid Rejects An Unexpected Metrics Stack Before RADOS Writes
    FOR    ${fault}    ${reason}    IN
    ...    metrics-enabled    Squid requires the no-metrics fixture
    ...    stray-exporter     The Squid fixture unexpectedly requested ceph-exporter
        Given a disposable command fixture for squid
        When the two Rook smoke phases run    ${fault}
        Then qualification fails with    ${reason}
        And the fixture contains no RADOS object
    END

Directory Access Alone Cannot Certify A Different Collector Account
    FOR    ${fault}    ${reason}    IN
    ...    wrong-uid    Collector UID differs from the image account
    ...    wrong-gid    Collector GID differs from the image account
        Given a disposable command fixture for tentacle
        When the two Rook smoke phases run    ${fault}
        Then qualification fails with    ${reason}
        And the fixture contains no RADOS object
    END

An Inaccessible Spool Leaves Permission Evidence And Prevents RADOS Writes
    Given a disposable command fixture for squid
    When the two Rook smoke phases run    collector-denied
    Then qualification fails with    Crash collector cannot use spool
    And the collector access evidence records    before-io    167    spool    ${False}
    And the fixture contains no RADOS object

An Unusable Posted Directory Fails Even With No Reports To Move
    FOR    ${phase}    IN    before-io    after-io
        Given a disposable command fixture for quincy
        When the two Rook smoke phases run    posted-readonly-${phase}
        Then qualification fails with    Crash collector cannot use posted
        And the collector access evidence records    ${phase}    64045    posted    ${False}
    END

A Root Probe Cannot Certify An Unprivileged Collector
    Given a disposable command fixture for tentacle
    When the two Rook smoke phases run    collector-root
    Then qualification fails with    Crash collector probe ran as root
    And the fixture contains no RADOS object

An Operator That Becomes Unavailable During I/O Fails Qualification
    Given a disposable command fixture for tentacle
    When the two Rook smoke phases run    operator-unavailable-after-io
    Then qualification fails with    Rook operator has no available replica
    And the fixture contains one RADOS object

Readback With A Missing Byte Fails Qualification
    Given a disposable command fixture for quincy
    When the two Rook smoke phases run    readback
    Then qualification fails with    RADOS readback differs from the original payload
    And File Should Exist    ${fixture}[root]/ceph-status-after-io.json

*** Keywords ***
Create fixture workspace
    ${workspace}=    Evaluate    tempfile.mkdtemp(prefix="rook-command-fixtures-")    tempfile
    VAR    ${workspace}    ${workspace}    scope=SUITE

A disposable command fixture for ${line}
    ${fixture}=    Fixture.Create Fixture    ${workspace}    ${line}
    VAR    ${fixture}    ${fixture}    scope=TEST

The two Rook smoke phases run
    [Arguments]    ${fault}=${EMPTY}
    ${rc}    ${output}=    Fixture.Run Fixture    ${fixture}    ${fault}
    VAR    ${rc}    ${rc}    scope=TEST
    VAR    ${output}    ${output}    scope=TEST

Qualification succeeds with both Robot reports
    Should Be Equal As Integers    ${rc}    0    ${output}
    FOR    ${phase}    IN    preflight    live
        File Should Exist    ${fixture}[root]/${phase}/output.xml
        File Should Exist    ${fixture}[root]/${phase}/report.html
    END

The evidence identifies the requested image in all five workloads
    FOR    ${file}    IN    running-images.json    running-images-after-io.json
        ${raw}=    Get File    ${fixture}[root]/${file}
        ${observed}=    Evaluate    json.loads($raw)    json
        Length Should Be    ${observed}    5
        FOR    ${container}    IN    @{observed}
            Should Be Equal    ${container}[image]    ${fixture}[image]
            Should Be Equal    ${container}[imageID]    docker-pullable://${fixture}[image]
        END
    END

The collector access evidence records
    [Arguments]    ${phase}    ${uid}    ${path}    ${writable}
    ${raw}=    Get File    ${fixture}[root]/crash-collector-${phase}.json
    ${collector}=    Evaluate    json.loads($raw)    json
    Should Be Equal As Integers    ${collector}[access][uid]    ${uid}
    Should Be Equal As Integers    ${collector}[access][ceph_uid]    64045
    Should Be Equal    ${collector}[access][${path}][write]    ${writable}
    Should Not Contain    ${raw}    "crash_files"

The pinned collector found no local crash files
    FOR    ${phase}    IN    before-io    after-io
        ${raw}=    Get File    ${fixture}[root]/crash-collector-${phase}.json
        ${collector}=    Evaluate    json.loads($raw)    json
        Should Be Equal    ${collector}[image]    ${fixture}[image]
        Should Be Equal As Integers    ${collector}[crash_files]    0
        Should Be Equal    ${collector}[access][posted][write]    ${True}
    END

The evidence records both Kubernetes versions
    Kubernetes version evidence records    clientVersion    ${fixture}[kubernetes]
    Kubernetes version evidence records    serverVersion    ${fixture}[kubernetes]

Kubernetes version evidence records
    [Arguments]    ${field}    ${version}
    ${raw}=    Get File    ${fixture}[root]/kubernetes-versions.json
    ${versions}=    Evaluate    json.loads($raw)    json
    Should Be Equal    ${versions}[${field}][gitVersion]    ${version}

The evidence identifies the available operator and its running version
    FOR    ${phase}    IN    before-io    after-io
        ${raw}=    Get File    ${fixture}[root]/rook-operator-${phase}.json
        ${operator}=    Evaluate    json.loads($raw)    json
        Should Be Equal    ${operator}[pod]    rook-ceph-operator-fixture
        Should Be Equal    ${operator}[image]    rook/ceph:${fixture}[rook]
        Should Start With    ${operator}[imageID]    docker-pullable://rook/ceph@sha256:
        Should Start With    ${operator}[version]    rook: ${fixture}[rook]\n
    END

The Ceph health evidence contains
    [Arguments]    ${phase}    ${code}
    ${raw}=    Get File    ${fixture}[root]/ceph-status-${phase}.json
    Should Contain    ${raw}    ${code}

The health poll observed recovery clear
    [Arguments]    ${phase}
    ${attempts}=    Get File    ${fixture}[root]/health-${phase}-attempts
    Should Be Equal As Integers    ${attempts}    2
    ${raw}=    Get File    ${fixture}[root]/ceph-status-${phase}.json
    ${status}=    Evaluate    json.loads($raw)    json
    Should Be Equal    ${status}[health][status]    HEALTH_OK

The crash evidence contains the daemon crash summary
    [Arguments]    ${phase}
    ${raw}=    Get File    ${fixture}[root]/ceph-crashes-${phase}.json
    ${crashes}=    Evaluate    json.loads($raw)    json
    Length Should Be    ${crashes}    1
    Should Be Equal    ${crashes}[0][crash_id]    fixture-osd-crash
    Should Be Equal    ${crashes}[0][entity_name]    osd.0
    Should Not Contain    ${raw}    backtrace

Preflight records the selected release and deployment versions
    ${raw}=    Get File    ${fixture}[root]/preflight.json
    ${subject}=    Evaluate    json.loads($raw)    json
    FOR    ${key}    IN    image    line    version    rook    kubernetes
        Should Be Equal    ${subject}[${key}]    ${fixture}[${key}]
    END

Qualification fails with
    [Arguments]    ${reason}
    Should Not Be Equal As Integers    ${rc}    0
    Should Contain    ${output}    ${reason}

The live phase never starts
    Directory Should Not Exist    ${fixture}[root]/live

The fixture contains no RADOS object
    ${objects}=    List Files In Directory    ${fixture}[root]    qualification-*
    Should Be Empty    ${objects}

The fixture contains one RADOS object
    ${objects}=    List Files In Directory    ${fixture}[root]    qualification-*
    Length Should Be    ${objects}    1
