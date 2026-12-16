*** Settings ***
Documentation    Qualify one published Beta digest on a single disposable host.
Resource         rook_beta.resource
Resource         cephadm_beta.resource
Library          CandidateSoak.py
Library          CandidateUpgrade.py

*** Variables ***
${LINE}           ${EMPTY}
${IMAGE}          ${EMPTY}
${STABLE}         ${EMPTY}
${SKIP_REASON}    ${EMPTY}

*** Test Cases ***
Rook Retains Replicated Data Throughout The Soak
    [Tags]    rook
    Given A disposable three-node Kubernetes cluster
    And Rook.Preload Ceph And Operator Images
    And Start A Private Rook Time Source
    And Wait Until Keyword Succeeds    4 minutes    5 seconds    Rook Clocks Are Synchronized
    And Rook deploys the pinned image and a client writes a RADOS object    8
    And Seed Persistent Data    rook    ${IMAGE}    ${OUTPUT DIR}
    When The Cluster Handles Repeated Creates Overwrites And Deletes
    Then Verified Writes And Deletes Cover Three Hours
    [Teardown]    Remove Rook And Check The Host

Cephadm Retains Replicated Data Throughout The Soak
    [Tags]    cephadm
    Given A Healthy Cephadm Cluster With Persistent Data    ${IMAGE}
    When The Cluster Handles Repeated Creates Overwrites And Deletes
    Then Verified Writes And Deletes Cover Three Hours
    [Teardown]    Remove the Cephadm test cluster

A Same-Series Upgrade Preserves Data And Accepts New Writes
    [Tags]    upgrade
    Given A Supported Stable Baseline
    And A Healthy Cephadm Cluster With Persistent Data    ${STABLE}
    When Upgrade To Pinned Beta    ${IMAGE}
    Then Cephadm finishes healthy without crashes
    And Verify Cluster And Data    ${IMAGE}    upgraded
    [Teardown]    Remove the Cephadm test cluster

*** Keywords ***
A Healthy Cephadm Cluster With Persistent Data
    [Arguments]    ${source}
    Provision Cluster    ${source}    ${EMPTY}    ${OUTPUT DIR}    0    ${LINE}
    Start Scenario
    The three Cephadm hosts are enrolled
    Read the running Cephadm storage digest
    A replicated RBD pool
    The RBD pool has three replicas
    Cephadm finishes healthy without crashes
    Seed Persistent Data    cephadm    ${source}    ${OUTPUT DIR}

The Cluster Handles Repeated Creates Overwrites And Deletes
    ${elapsed}    ${completed}=    Exercise The Cluster    ${IMAGE}
    VAR    ${ELAPSED}    ${elapsed}    scope=TEST
    VAR    ${COMPLETED}    ${completed}    scope=TEST

Verified Writes And Deletes Cover Three Hours
    Should Be True    $ELAPSED >= 10800
    Should Be Equal As Integers    ${COMPLETED}    9000

A Supported Stable Baseline
    IF    not $STABLE
        Should Not Be Empty    ${SKIP_REASON}
        Skip    ${SKIP_REASON}
    END
    Should Not Be Equal    ${STABLE}    ${IMAGE}
