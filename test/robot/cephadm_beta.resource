*** Settings ***
Library    CephadmSteps.py
Library    OperatingSystem

*** Keywords ***
Three Cephadm hosts running the pinned image
    Remove File    ${OUTPUT DIR}/cephadm.digest
    Should Not Be Empty    ${LINE}    Beta requires an explicit release line.
    Provision Cluster    ${IMAGE}    ${EMPTY}    ${OUTPUT DIR}    0    ${LINE}
    Start Scenario
    The three Cephadm hosts are enrolled
    Read the running Cephadm storage digest

A client writes a known payload to a replicated RBD image
    A replicated RBD pool
    A known payload is imported into an RBD image

Three Cephadm storage hosts serve the exact data and finish healthy
    The RBD pool has three replicas
    Exporting the RBD image returns the original payload
    ${digest}=    Read the running Cephadm storage digest
    Cephadm finishes healthy without crashes
    Create File    ${OUTPUT DIR}/cephadm.digest    ${digest}\n

Remove the Cephadm test cluster
    TRY
        Finalize Scenario    ${TEST STATUS}
    FINALLY
        Finalize Cluster    ${TEST STATUS}
    END
