*** Settings ***
Documentation    Exercise the Quincy Cephadm canary without a cluster or elevated privileges.
Library          OperatingSystem
Library          Process
Test Setup       Set Up Fake Commands
Test Teardown    Remove Directory    ${WORK}    recursive=True

*** Variables ***
${IMAGE}    localhost:5000/canonical/ceph:latest

*** Test Cases ***
OSDs Must All Be Up And In In The Same Map
    ${result}=    Run Canary    wait_osds_ready    3    ${IMAGE}    mode=converge
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    Should Contain    ${result.stdout}    [3,2,3]
    Should Contain    ${result.stdout}    [3,3,2]
    Should Contain    ${result.stdout}    [3,3,3]

Unready OSDs Time Out With Diagnostics
    ${result}=    Run Canary    wait_osds_ready    3    ${IMAGE}    mode=stuck
    Should Be Equal As Integers    ${result.rc}    1    ${result.stderr}
    Should Contain    ${result.stderr}    Timed out waiting for 3 OSDs up and in
    ${commands}=    Get File    ${WORK}/commands
    Should Contain    ${commands}    health detail
    Should Contain    ${commands}    orch device ls --wide

Restful Canary Fails If The Image Cannot Generate A Certificate
    ${result}=    Run Canary    test_restful_cert    ${IMAGE}    mode=bad-cert
    Should Be Equal As Integers    ${result.rc}    42    ${result.stderr}
    ${commands}=    Get File    ${WORK}/commands
    Should Be Equal    ${commands}    cephadm --image ${IMAGE} shell -- ceph mgr module enable restful\ncephadm --image ${IMAGE} shell -- ceph restful create-self-signed-cert\n
*** Keywords ***
Set Up Fake Commands
    ${tmp}=    Evaluate    tempfile.mkdtemp()    modules=tempfile
    Set Test Variable    ${WORK}    ${tmp}
    ${sudo}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    echo "$*" >> "$WORK/commands"
    ...    case "$*" in
    ...    *' status -f json')
    ...    [ "$1 $2 $3" = "cephadm --image $IMAGE" ] || exit 2
    ...    n=$(wc -l < "$WORK/commands")
    ...    if [ "$MODE" = converge ] && [ "$n" -eq 3 ]; then up=3; in=3
    ...    elif [ "$MODE" = converge ] && [ "$n" -eq 2 ]; then up=3; in=2
    ...    else up=2; in=3; fi
    ...    printf '{"osdmap":{"num_osds":3,"num_up_osds":%s,"num_in_osds":%s}}\\n' "$up" "$in";;
    ...    *' create-self-signed-cert') [ "$MODE" != bad-cert ] || exit 42;;
    ...    esac
    Create File    ${WORK}/sudo    ${sudo}
    Create File    ${WORK}/sleep    \#!/bin/sh\nexit 0\n
    ${result}=    Run Process    chmod    +x    ${WORK}/sudo    ${WORK}/sleep
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}

Run Canary
    [Arguments]    ${action}    @{args}    ${mode}
    ${result}=    Run Process    bash    test/scripts/cephadm_helper.sh    ${action}    @{args}
    ...    env:PATH=${WORK}:%{PATH}    env:WORK=${WORK}    env:MODE=${mode}    env:IMAGE=${IMAGE}
    ...    timeout=5s    on_timeout=kill
    RETURN    ${result}
