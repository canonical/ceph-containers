*** Settings ***
Documentation    Exercise receipt preparation and alias admission; all external tools are fakes.
Library          OperatingSystem
Library          Process
Test Setup       Prepare Fake Tools And Inventory
Test Teardown    Remove Directory    ${WORK}    recursive=True

*** Variables ***
${REPO}     ghcr.io/canonical/ceph
${SHA}      943b7f1edd0d6c0d1c435f6094dbe1f7782951dd
${TAG}      rock/quincy/17.2.9/amd64/20261204T080910123Z
${REF}      refs/heads/stable/quincy

*** Test Cases ***
Only Quincy Edge Advances By Digest After Draft Assets Upload
    ${result}=    Admit
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    ${events}=    Get File    ${WORK}/events
    ${expected}=    Catenate    SEPARATOR=\n
    ...    create ${TAG}
    ...    upload ${TAG}
    ...    copy ${REPO}@${DIGEST} ${REPO}:quincy-edge
    ...    inspect docker://${REPO}:quincy-edge
    Should Be Equal    ${events.strip()}    ${expected}
    ${output}=    Get File    ${WORK}/output
    Should Be Equal    ${output.strip()}    release=${TAG}

Untrusted Ref Cannot Write Aliases Or Receipts
    ${result}=    Admit    ref=refs/heads/stable/squid
    Should Be Equal As Integers    ${result.rc}    1
    File Should Not Exist    ${WORK}/events
    File Should Not Exist    ${WORK}/output

Stale Quincy Run Does Not Update Edge
    ${result}=    Admit    head=different
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    File Should Not Exist    ${WORK}/events
    File Should Not Exist    ${WORK}/output

Quincy Advancing During Asset Upload Leaves Only A Draft
    ${result}=    Admit    fail=advance
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    ${events}=    Get File    ${WORK}/events
    Should Contain    ${events}    upload ${TAG}
    Should Not Contain    ${events}    copy
    File Should Not Exist    ${WORK}/output

Changed Revision Manifest Does Not Update Edge
    ${result}=    Admit    digest=sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
    Should Be Equal As Integers    ${result.rc}    1
    File Should Not Exist    ${WORK}/events
    File Should Not Exist    ${WORK}/output

Missing Inventory Does Not Update Edge
    Remove File    ${WORK}/inventory/sbom.spdx.json
    ${result}=    Admit
    Should Be Equal As Integers    ${result.rc}    1
    File Should Not Exist    ${WORK}/events
    File Should Not Exist    ${WORK}/output

Failed Receipt Upload Does Not Update Edge
    ${result}=    Admit    fail=upload
    Should Be Equal As Integers    ${result.rc}    1
    ${events}=    Get File    ${WORK}/events
    Should Not Contain    ${events}    copy
    File Should Not Exist    ${WORK}/output

Failed Alias Copy Prevents Receipt Publication
    ${result}=    Admit    fail=copy
    Should Be Equal As Integers    ${result.rc}    1
    ${events}=    Get File    ${WORK}/events
    Should Not Contain    ${events}    inspect
    File Should Not Exist    ${WORK}/output

Wrong Alias Read Back Prevents Receipt Publication
    ${result}=    Admit    fail=readback
    Should Be Equal As Integers    ${result.rc}    1
    Should Contain    ${result.stderr}    Digest mismatch for quincy-edge
    File Should Not Exist    ${WORK}/output

*** Keywords ***
Prepare Fake Tools And Inventory
    ${tmp}=    Evaluate    tempfile.mkdtemp()    modules=tempfile
    Set Test Variable    ${WORK}    ${tmp}
    ${digest}=    Evaluate    'sha256:' + hashlib.sha256(b'revision manifest').hexdigest()    modules=hashlib
    Set Test Variable    ${DIGEST}    ${digest}
    ${git}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    [ "$*" = 'ls-remote --exit-code origin refs/heads/stable/quincy' ] || exit 2
    ...    if [ "$FAIL" = advance ] && grep -q '^upload ' "$WORK/events" 2>/dev/null; then HEAD_SHA=advanced; fi
    ...    printf '%s\\trefs/heads/stable/quincy\\n' "$HEAD_SHA"
    ${gh}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    [ "$1" = release ] || exit 2
    ...    case "$2" in
    ...    view) exit 1;;
    ...    create|upload) printf '%s %s\\n' "$2" "$3" >> "$WORK/events"; [ "$2" != "$FAIL" ];;
    ...    *) exit 2;;
    ...    esac
    ${skopeo}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    case "$1 $2" in
    ...    'inspect --raw')
    ...    case "$3" in
    ...    *:quincy-edge)
    ...    printf 'inspect %s\\n' "$3" >> "$WORK/events"
    ...    if [ "$FAIL" = readback ]; then printf 'wrong manifest'; exit 0; fi
    ...    [ -f "$WORK/alias" ] || exit 2;;
    ...    *:17.2.9-amd64-20261204T080910123Z) :;;
    ...    *) exit 2;;
    ...    esac
    ...    printf 'revision manifest';;
    ...    *) exit 2;;
    ...    esac
    ${docker}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    [ "$1 $2 $3 $4 $5" = 'buildx imagetools create --prefer-index=false --tag' ] || exit 2
    ...    printf 'copy %s %s\\n' "$7" "$6" >> "$WORK/events"
    ...    [ "$FAIL" != copy ] && touch "$WORK/alias"
    Create File    ${WORK}/git    ${git}
    Create File    ${WORK}/gh    ${gh}
    Create File    ${WORK}/skopeo    ${skopeo}
    Create File    ${WORK}/docker    ${docker}
    Create File    ${WORK}/inventory/sbom.spdx.json    SPDX fixture
    Create File    ${WORK}/inventory/packages.tsv    package fixture
    Create File    ${WORK}/inventory/kubectl.txt    kubectl fixture
    ${result}=    Run Process    chmod    +x    ${WORK}/git    ${WORK}/gh    ${WORK}/skopeo    ${WORK}/docker
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}

Admit
    [Arguments]    ${ref}=${REF}    ${head}=${SHA}    ${digest}=${DIGEST}    ${fail}=${EMPTY}
    ${result}=    Run Process    bash    scripts/admit-quincy-edge    ${WORK}/inventory
    ...    env:PATH=${WORK}:%{PATH}    env:WORK=${WORK}    env:FAIL=${fail}    env:HEAD_SHA=${head}
    ...    env:GITHUB_REPOSITORY=canonical/ceph-containers    env:GITHUB_REF=${ref}    env:GITHUB_SHA=${SHA}
    ...    env:GITHUB_SERVER_URL=https://github.com    env:GITHUB_RUN_ID=42    env:GITHUB_RUN_ATTEMPT=1
    ...    env:GITHUB_OUTPUT=${WORK}/output    env:GITHUB_STEP_SUMMARY=${WORK}/summary
    ...    env:DIGEST=${digest}    env:VERSION=17.2.9    env:PKG_VERSION=17.2.9-0ubuntu0.22.04.2
    ...    env:REVISION=17.2.9-amd64-20261204T080910123Z    timeout=5s    on_timeout=kill
    RETURN    ${result}
