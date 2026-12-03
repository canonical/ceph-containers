*** Settings ***
Documentation    Exercise the timestamp publisher's fail-closed GHCR lookup without network access.
Library          OperatingSystem
Library          Process
Suite Setup      Prepare Registry Responses
Suite Teardown   Remove Directory    ${BIN}    recursive=True

*** Test Cases ***
Debian Repack Suffix Is Not Part Of The Ceph Version
    ${result}=    Run Process    bash    ${CURDIR}/../../scripts/tentacle-version    20.2.4+ds-0ubuntu1~bpo26.04.1~ppa202609282139
    Should Be Equal As Integers    ${result.rc}    0
    Should Be Equal    ${result.stdout}    20.2.4

Unused Timestamp Becomes The Revision
    ${result}=    Probe    404    MANIFEST_UNKNOWN
    Should Be Equal As Integers    ${result.rc}    0
    Should Match Regexp    ${result.stdout}    ^20\\.2\\.4-amd64-[0-9]{8}T[0-9]{9}Z$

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
    ${result}=    Run Process    bash    ${CURDIR}/../../scripts/tentacle-revision    20.2.4    amd64
    ...    env:PATH=${BIN}:%{PATH}    env:CODE=${code}    env:ERROR=${error}    timeout=5s    on_timeout=kill
    RETURN    ${result}
