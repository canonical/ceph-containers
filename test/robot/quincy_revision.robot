*** Settings ***
Documentation    Quincy package selection and digest qualification, using no registry or Docker daemon.
Library          OperatingSystem
Library          Process
Suite Setup      Prepare Fake Tools
Suite Teardown   Remove Directory    ${BIN}    recursive=True

*** Variables ***
${DIGEST}    sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
${IMAGE}     ghcr.io/canonical/ceph@${DIGEST}

*** Test Cases ***
Jammy Package Revisions Preserve The Upstream Quincy Version
    FOR    ${package}    IN    17.2.7-0ubuntu0.22.04.3    2:17.2.9+ds1-0ubuntu0.22.04.2~esm1
        ${result}=    Run Process    bash    scripts/quincy-version    ${package}
        Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
        Should Match Regexp    ${result.stdout}    ^17\\.2\\.[79]$
    END

Other Ceph Lines And Malformed Debian Versions Cannot Be Selected
    FOR    ${package}    IN    18.2.7-0ubuntu1    17.1.7-0ubuntu1    17.20.7-0ubuntu1    17.2.7junk-0ubuntu1
        ${result}=    Run Process    bash    scripts/quincy-version    ${package}
        Should Be Equal As Integers    ${result.rc}    1    ${result.stderr}
        Should Contain    ${result.stderr}    Not a Quincy package version
    END

Apt Selection Ignores Noise And Identical Log Entries
    Create File    ${BIN}/apt.log    Build Version: 1.7.2\n2026-01-01 :: Version: 17.2.9-0ubuntu0.22.04.2\nVersion: 17.2.9-0ubuntu0.22.04.2\n
    ${result}=    Run Process    bash    scripts/quincy-select-package    ${BIN}/apt.log
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    Should Be Equal    ${result.stdout}    17.2.9-0ubuntu0.22.04.2

Rockcraft Prefix Without A Timestamp Is Supported
    Create File    ${BIN}/apt.log    :: Version: 17.2.9-0ubuntu0.22.04.2\n
    ${result}=    Run Process    bash    scripts/quincy-select-package    ${BIN}/apt.log
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    Should Be Equal    ${result.stdout}    17.2.9-0ubuntu0.22.04.2

Apt Selection Rejects Conflicting Release And Security Candidates
    Create File    ${BIN}/apt.log    Version: 17.2.7-0ubuntu0.22.04.1\nVersion: 17.2.9-0ubuntu0.22.04.2\n
    ${result}=    Run Process    bash    scripts/quincy-select-package    ${BIN}/apt.log
    Should Be Equal As Integers    ${result.rc}    1    ${result.stderr}
    Should Contain    ${result.stderr}    Expected one

Smoke Test Accepts Only The Selected Package On The Pinned Image
    ${result}=    Smoke    17.2.9-0ubuntu0.22.04.2    amd64    linux/amd64    17.2.9
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    Should Start With    ${result.stdout}    ceph version 17.2.9

Smoke Test Rejects Different Package Revisions Or Architectures
    FOR    ${pkg}    ${deb_arch}    ${oci_platform}    ${ceph}    IN
    ...    17.2.9-0ubuntu0.22.04.1    amd64    linux/amd64    17.2.9
    ...    17.2.9-0ubuntu0.22.04.2    arm64    linux/amd64    17.2.9
    ...    17.2.9-0ubuntu0.22.04.2    amd64    linux/arm64    17.2.9
    ...    17.2.9-0ubuntu0.22.04.2    amd64    linux/amd64    18.2.9
        ${result}=    Smoke    ${pkg}    ${deb_arch}    ${oci_platform}    ${ceph}
        Should Be Equal As Integers    ${result.rc}    1    ${result.stderr}
        Should Contain    ${result.stderr}    does not match
    END

Unused Timestamp Allocates A Unique Revision
    ${result}=    Probe    404    MANIFEST_UNKNOWN
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    Should Be Equal    ${result.stdout}    17.2.9-amd64-20261204T080910123Z

Existing Or Inconclusive Registry Responses Cannot Allocate A Revision
    FOR    ${status}    ${error}    IN    200    UNUSED    403    DENIED    404    NAME_UNKNOWN    503    UNAVAILABLE
        ${result}=    Probe    ${status}    ${error}
        Should Be Equal As Integers    ${result.rc}    1    ${result.stderr}
        Should Contain    ${result.stderr}    did not confirm an unused tag
        Should Be Empty    ${result.stdout}
    END

*** Keywords ***
Prepare Fake Tools
    ${tmp}=    Evaluate    tempfile.mkdtemp()    modules=tempfile
    Set Suite Variable    ${BIN}    ${tmp}
    ${docker}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    case "$1 $2" in
    ...    'pull '*) [ "$2" = "$IMAGE" ];;
    ...    'image inspect') [ "$5" = "$IMAGE" ] && printf '%s\\n' "$OCI_PLATFORM";;
    ...    'run --rm')
    ...    [ "$5" = "$IMAGE" ] || exit 2
    ...    case "$4" in
    ...    dpkg-query) printf 'installed\\t%s\\t%s\\n' "$PACKAGE" "$DEB_ARCH";;
    ...    ceph) printf 'ceph version %s (hash) quincy (stable)\\n' "$CEPH";;
    ...    *) exit 2;;
    ...    esac;;
    ...    *) exit 2;;
    ...    esac
    ${curl}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    if [ "$1" = '-fsS' ]; then echo '{"token":"public"}'; exit 0; fi
    ...    while [ "$#" -gt 0 ] && [ "$1" != -o ]; do shift; done
    ...    printf '{"errors":[{"code":"%s"}]}' "$ERROR" > "$2"
    ...    printf '%s' "$CODE"
    Create File    ${BIN}/docker    ${docker}
    Create File    ${BIN}/curl    ${curl}
    Create File    ${BIN}/date    \#!/bin/sh\nprintf '20261204T080910123Z\\n'\n
    ${result}=    Run Process    chmod    +x    ${BIN}/docker    ${BIN}/curl    ${BIN}/date
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}

Smoke
    [Arguments]    ${pkg}    ${deb_arch}    ${oci_platform}    ${ceph}
    ${result}=    Run Process    bash    scripts/quincy-smoke    ${IMAGE}    17.2.9-0ubuntu0.22.04.2
    ...    env:PATH=${BIN}:%{PATH}    env:IMAGE=${IMAGE}    env:PACKAGE=${pkg}    env:DEB_ARCH=${deb_arch}
    ...    env:OCI_PLATFORM=${oci_platform}    env:CEPH=${ceph}    timeout=5s    on_timeout=kill
    RETURN    ${result}

Probe
    [Arguments]    ${code}    ${error}
    ${result}=    Run Process    bash    scripts/quincy-revision    17.2.9
    ...    env:PATH=${BIN}:%{PATH}    env:CODE=${code}    env:ERROR=${error}    timeout=5s    on_timeout=kill
    RETURN    ${result}
