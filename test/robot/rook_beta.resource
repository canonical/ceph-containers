*** Settings ***
Library    OperatingSystem
Library    ../scripts/rook_smoke.py    AS    Rook

*** Keywords ***
A disposable three-node Kubernetes cluster
    Rook.Start Nodes    ${LINE}    ${IMAGE}    ${OUTPUT DIR}

Rook deploys the pinned image and a client writes a RADOS object
    [Arguments]    ${pg_count}=${0}
    Rook.Deploy Cluster    ${pg_count}
    IF    $pg_count
        Wait Until Keyword Succeeds    6 minutes    10 seconds    Rook.Fixed Placement Groups Are Ready    ${pg_count}
    END
    Wait Until Keyword Succeeds    6 minutes    10 seconds    Rook.Storage Is Ready    before-io
    Wait Until Keyword Succeeds    3 minutes    10 seconds    Rook.Inspect Running Cluster    before-io
    ${payload}=    Rook.Write Test Object
    VAR    ${ROOK_PAYLOAD}    ${payload}    scope=TEST

Three Rook storage nodes serve the exact data and finish healthy
    ${actual}=    Rook.Read Test Object
    Should Be Equal    ${actual}    ${ROOK_PAYLOAD}    RADOS returned different bytes.
    Wait Until Keyword Succeeds    4 minutes    10 seconds    Rook.Storage Is Ready    after-io
    ${digest}=    Rook.Inspect Running Cluster    after-io
    Rook.Verify Object Placement
    Create File    ${OUTPUT DIR}/rook.digest    ${digest}\n

Remove the Rook test cluster
    Rook.Collect Diagnostics And Delete Nodes
