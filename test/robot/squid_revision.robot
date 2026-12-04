*** Settings ***
Documentation    Exercise the timestamp publisher's fail-closed GHCR lookup without network access.
Library          OperatingSystem
Library          Process
Suite Setup      Prepare Registry Responses
Suite Teardown   Remove Directory    ${BIN}    recursive=True

*** Test Cases ***
Noble Security Revision Is Not Part Of The Ceph Version
    ${result}=    Run Process    bash    ${CURDIR}/../../scripts/squid-version    19.2.3-0ubuntu0.24.04.3
    Should Be Equal As Integers    ${result.rc}    0
    Should Be Equal    ${result.stdout}    19.2.3

Wrong Point Release Cannot Qualify
    FOR    ${version}    IN    20.2.3-0ubuntu1    19.2.4-0ubuntu1
        ${result}=    Run Process    bash    ${CURDIR}/../../scripts/squid-version    ${version}
        Should Not Be Equal As Integers    ${result.rc}    0
    END

Unused Timestamp Becomes The Revision
    ${result}=    Probe    404    MANIFEST_UNKNOWN
    Should Be Equal As Integers    ${result.rc}    0
    Should Match Regexp    ${result.stdout}    ^19\\.2\\.3-amd64-[0-9]{8}T[0-9]{9}Z$

Never Overwrite An Existing Revision
    ${result}=    Probe    200    unused
    Should Not Be Equal As Integers    ${result.rc}    0
    Should Be Empty    ${result.stdout}

Inconclusive Lookups Cannot Allocate A Revision
    FOR    ${status}    ${error}    IN    403    DENIED    404    NAME_UNKNOWN    503    UNAVAILABLE
        ${result}=    Probe    ${status}    ${error}
        Should Not Be Equal As Integers    ${result.rc}    0
        Should Be Empty    ${result.stdout}
    END

*** Keywords ***
Prepare Registry Responses
    ${tmp}=    Evaluate    tempfile.mkdtemp()    modules=tempfile
    Set Suite Variable    ${BIN}    ${tmp}
    ${script}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    if [ "$1" = '-fsS' ]; then echo '{"token":"public"}'; exit 0; fi
    ...    while [ "$1" != -o ]; do shift; done
    ...    printf '{"errors":[{"code":"%s"}]}' "$ERROR" > "$2"
    ...    printf '%s' "$CODE"
    Create File    ${BIN}/curl    ${script}
    ${result}=    Run Process    chmod    +x    ${BIN}/curl
    Should Be Equal As Integers    ${result.rc}    0

Probe
    [Arguments]    ${code}    ${error}
    ${result}=    Run Process    bash    ${CURDIR}/../../scripts/squid-revision    19.2.3    amd64
    ...    env:PATH=${BIN}:%{PATH}    env:CODE=${code}    env:ERROR=${error}    timeout=5s    on_timeout=kill
    RETURN    ${result}
