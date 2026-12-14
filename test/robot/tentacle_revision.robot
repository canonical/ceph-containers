*** Settings ***
Documentation    Exercise the timestamp publisher's fail-closed GHCR lookup without network access.
Library          OperatingSystem
Library          Process
Suite Setup      Prepare Registry Responses
Suite Teardown   Remove Directory    ${BIN}    recursive=True

*** Test Cases ***
Debian Repack Suffix Is Not Part Of The Ceph Version
    Given A Debian Package Version    20.2.4+ds-0ubuntu1~bpo26.04.1~ppa202609282139
    When The Ceph Version Is Extracted
    Then The Ceph Version Should Be    20.2.4

Unused Timestamp Becomes The Revision
    Given The Registry Responds With    404    MANIFEST_UNKNOWN
    When A New Revision Is Requested
    Then A Timestamped Revision Should Be Allocated

Never Overwrite An Existing Revision
    Given The Registry Responds With    200    unused
    When A New Revision Is Requested
    Then No Revision Should Be Allocated

Inconclusive Lookups Cannot Allocate A Revision
    FOR    ${status}    ${error}    IN    403    DENIED    404    NAME_UNKNOWN    503    UNAVAILABLE
        Given The Registry Responds With    ${status}    ${error}
        When A New Revision Is Requested
        Then No Revision Should Be Allocated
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

A Debian Package Version
    [Arguments]    ${version}
    VAR    ${package}    ${version}    scope=TEST

The Ceph Version Is Extracted
    ${result}=    Run Process    bash    ${CURDIR}/../../scripts/tentacle-version    ${package}
    VAR    ${response}    ${result}    scope=TEST

The Ceph Version Should Be
    [Arguments]    ${expected}
    Should Be Equal As Integers    ${response.rc}    0    ${response.stderr}
    Should Be Equal    ${response.stdout}    ${expected}

The Registry Responds With
    [Arguments]    ${code}    ${error}
    VAR    ${http_status}    ${code}    scope=TEST
    VAR    ${registry_error}    ${error}    scope=TEST

A New Revision Is Requested
    ${result}=    Run Process    bash    ${CURDIR}/../../scripts/tentacle-revision    20.2.4    amd64
    ...    env:PATH=${BIN}:%{PATH}    env:CODE=${http_status}    env:ERROR=${registry_error}    timeout=5s    on_timeout=kill
    VAR    ${response}    ${result}    scope=TEST

A Timestamped Revision Should Be Allocated
    Should Be Equal As Integers    ${response.rc}    0    ${response.stderr}
    Should Match Regexp    ${response.stdout}    ^20\\.2\\.4-amd64-[0-9]{8}T[0-9]{9}Z$

No Revision Should Be Allocated
    Should Not Be Equal As Integers    ${response.rc}    0
    Should Be Empty    ${response.stdout}
