*** Settings ***
Documentation    Quincy ROCK version adoption and digest qualification, using no registry or Docker daemon.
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

Version Comes From The Packed Quincy ROCK Label
    ${result}=    Inspect ROCK    amd64    17.2.9
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    Should Be Equal    ${result.stdout}    17.2.9

Packed ROCK Must Advertise A Quincy Version And Amd64
    FOR    ${arch}    ${version}    IN    amd64    0.1    amd64    18.2.9    arm64    17.2.9
        ${result}=    Inspect ROCK    ${arch}    ${version}
        Should Be Equal As Integers    ${result.rc}    1    ${result.stderr}
        Should Be Empty    ${result.stdout}
    END

Packed Image Qualification Retains The Full Installed Package Version
    ${package}=    Set Variable    2:17.2.9+ds1-0ubuntu0.22.04.2~esm1
    ${result}=    Run Process    bash    scripts/quincy-installed-package    ${IMAGE}
    ...    env:PATH=${BIN}:%{PATH}    env:IMAGE=${IMAGE}    env:PACKAGE=${package}    env:DEB_ARCH=amd64
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    Should Be Equal    ${result.stdout}    ${package}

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

Smoke Test Rejects Missing Or Incorrect Ceph Image Labels
    FOR    ${label}    IN    ${EMPTY}    false    true
        ${result}=    Smoke    17.2.9-0ubuntu0.22.04.2    amd64    linux/amd64    17.2.9    ${label}
        Should Be Equal As Integers    ${result.rc}    1    ${result.stderr}
        Should Contain    ${result.stderr}    Expected ceph=True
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
    ...    'image inspect')
    ...    [ "$5" = "$IMAGE" ] || exit 2
    ...    case "$4" in
    ...    '{{.Os}}/{{.Architecture}}') printf '%s\\n' "$OCI_PLATFORM";;
    ...    '{{index .Config.Labels "ceph"}}') printf '%s\\n' "$CEPH_LABEL";;
    ...    *) exit 2;;
    ...    esac;;
    ...    'run --rm')
    ...    [ "$3" != --pull=never ] || shift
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
    ${skopeo}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    [ "$*" = 'inspect --config oci-archive:ceph.rock' ] || exit 2
    ...    printf '{"os":"linux","architecture":"%s","config":{"Labels":{"org.opencontainers.image.version":"%s"}}}' "$ARCH" "$VERSION"
    Create File    ${BIN}/docker    ${docker}
    Create File    ${BIN}/curl    ${curl}
    Create File    ${BIN}/date    \#!/bin/sh\nprintf '20261204T080910123Z\\n'\n
    Create File    ${BIN}/rockcraft.skopeo    ${skopeo}
    ${result}=    Run Process    chmod    +x    ${BIN}/docker    ${BIN}/curl    ${BIN}/date    ${BIN}/rockcraft.skopeo
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}

Inspect ROCK
    [Arguments]    ${arch}    ${version}
    ${result}=    Run Process    bash    scripts/quincy-rock-version    ceph.rock
    ...    env:PATH=${BIN}:%{PATH}    env:ARCH=${arch}    env:VERSION=${version}    timeout=5s    on_timeout=kill
    RETURN    ${result}

Smoke
    [Arguments]    ${pkg}    ${deb_arch}    ${oci_platform}    ${ceph}    ${label}=True
    ${result}=    Run Process    bash    scripts/quincy-smoke    ${IMAGE}    17.2.9-0ubuntu0.22.04.2
    ...    env:PATH=${BIN}:%{PATH}    env:IMAGE=${IMAGE}    env:PACKAGE=${pkg}    env:DEB_ARCH=${deb_arch}
    ...    env:OCI_PLATFORM=${oci_platform}    env:CEPH=${ceph}    env:CEPH_LABEL=${label}
    ...    timeout=5s    on_timeout=kill
    RETURN    ${result}

Probe
    [Arguments]    ${code}    ${error}
    ${result}=    Run Process    bash    scripts/quincy-revision    17.2.9
    ...    env:PATH=${BIN}:%{PATH}    env:CODE=${code}    env:ERROR=${error}    timeout=5s    on_timeout=kill
    RETURN    ${result}
