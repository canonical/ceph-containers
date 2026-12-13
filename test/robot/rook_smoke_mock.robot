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
        And the evidence identifies the requested image in all five workloads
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
    ...    wrong-pod    rook-ceph-osd-3/osd: expected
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

Readback With A Missing Byte Fails Qualification
    Given a disposable command fixture for quincy
    When the two Rook smoke phases run    readback
    Then qualification fails with    RADOS readback differs from the original payload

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
    ${raw}=    Get File    ${fixture}[root]/running-images.json
    ${observed}=    Evaluate    json.loads($raw)    json
    Length Should Be    ${observed}    5
    FOR    ${container}    IN    @{observed}
        Should Be Equal    ${container}[image]    ${fixture}[image]
        Should Be Equal    ${container}[imageID]    docker-pullable://${fixture}[image]
    END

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
