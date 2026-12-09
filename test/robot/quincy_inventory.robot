*** Settings ***
Documentation    Check digest-only inventory input and the installed package list without running a container.
Library          OperatingSystem
Library          Process
Suite Setup      Prepare Fake Tools
Suite Teardown   Remove Directory    ${WORK}    recursive=True

*** Variables ***
${IMAGE}    ghcr.io/canonical/ceph@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa

*** Test Cases ***
Mutable Tags Cannot Be Inventoried
    ${result}=    Inventory    ghcr.io/canonical/ceph:quincy-edge
    Should Be Equal As Integers    ${result.rc}    1    ${result.stderr}
    Directory Should Not Exist    ${WORK}/inventory

Inventory Keeps Full Versions And Excludes Removed Packages
    ${result}=    Inventory    ${IMAGE}
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    ${packages}=    Get File    ${WORK}/inventory/packages.tsv
    Should Contain    ${packages}    ceph-common\t2:17.2.9-0ubuntu0.22.04.2\tamd64
    Should Contain    ${packages}    libssl3\t3.0.2-0ubuntu1.23\tamd64
    Should Not Contain    ${packages}    removed-package
    File Should Not Be Empty    ${WORK}/inventory/sbom.spdx.json
    ${kubectl}=    Get File    ${WORK}/inventory/kubectl.txt
    Should Contain    ${kubectl}    path: /bin/kubectl
    Should Contain    ${kubectl}    k8s.io/kubectl

*** Keywords ***
Prepare Fake Tools
    ${tmp}=    Evaluate    tempfile.mkdtemp()    modules=tempfile
    Set Suite Variable    ${WORK}    ${tmp}
    ${docker}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    [ "$5" = "$IMAGE" ] || exit 2
    ...    case "$4" in
    ...    dpkg-query) printf 'installed\\tceph-common\\t2:17.2.9-0ubuntu0.22.04.2\\tamd64\\ninstalled\\tlibssl3\\t3.0.2-0ubuntu1.23\\tamd64\\nconfig-files\\tremoved-package\\t1-1\\tall\\n';;
    ...    sh) echo /bin/kubectl;;
    ...    cat) [ "$6" = /bin/kubectl ] && echo kubectl-bytes;;
    ...    *) exit 2;;
    ...    esac
    ${syft}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    [ "$1 $2 $3" = "scan registry:$IMAGE -o" ] || exit 2
    ...    printf '{"spdxVersion":"SPDX-2.3","packages":[{"name":"ceph-common"}]}' > "\${4#spdx-json=}"
    ${go}=    Catenate    SEPARATOR=\n
    ...    \#!/bin/sh
    ...    [ "$1 $2" = 'version -m' ] && grep -qx 'kubectl-bytes' "$3" || exit 2
    ...    echo 'dep k8s.io/kubectl v0.27.2'
    Create File    ${WORK}/docker    ${docker}
    Create File    ${WORK}/syft    ${syft}
    Create File    ${WORK}/go    ${go}
    ${result}=    Run Process    chmod    +x    ${WORK}/docker    ${WORK}/syft    ${WORK}/go
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}

Inventory
    [Arguments]    ${image}
    ${result}=    Run Process    bash    scripts/quincy-inventory    ${image}    ${WORK}/inventory
    ...    env:PATH=${WORK}:%{PATH}    env:IMAGE=${IMAGE}    timeout=5s    on_timeout=kill
    RETURN    ${result}
