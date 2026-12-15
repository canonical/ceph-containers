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
${SECONDS}        7200
${INTERVAL}       300

*** Test Cases ***
Rook Retains Replicated Data Throughout The Soak
    [Tags]    rook
    Given A disposable three-node Kubernetes cluster
    And Start A Private Rook Time Source
    And Wait Until Keyword Succeeds    4 minutes    5 seconds    Rook Clocks Are Synchronized
    And Rook deploys the pinned image and a client writes a RADOS object
    And Seed Persistent Data    rook    ${IMAGE}    ${OUTPUT DIR}
    When The Cluster Is Observed For The Full Soak
    Then The Last Successful Readback Covers The Full Window
    [Teardown]    Remove Rook And Check The Host

Cephadm Retains Replicated Data Throughout The Soak
    [Tags]    cephadm
    Given A Healthy Cephadm Cluster With Persistent Data    ${IMAGE}
    When The Cluster Is Observed For The Full Soak
    Then The Last Successful Readback Covers The Full Window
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

The Cluster Is Observed For The Full Soak
    ${elapsed}=    Observe The Cluster    ${IMAGE}    ${SECONDS}    ${INTERVAL}
    VAR    ${ELAPSED}    ${elapsed}    scope=TEST

The Last Successful Readback Covers The Full Window
    Should Be True    $ELAPSED >= int($SECONDS)

A Supported Stable Baseline
    IF    not $STABLE
        Should Not Be Empty    ${SKIP_REASON}
        Skip    ${SKIP_REASON}
    END
    Should Not Be Equal    ${STABLE}    ${IMAGE}
