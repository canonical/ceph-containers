*** Settings ***
Documentation    Check the evidence retained across a partial rerun of Beta qualification.
Library          EvidenceSteps.py
Library          WorkflowSteps.py

*** Test Cases ***
A Partial Retry Identifies Both Original And Retried Diagnostics
    Given The Resolver Reports    qualify
    And The Smoke Results Are    cephadm=success    rook=success
    And The Client Upload    rook    303    2
    When Qualification Is Evaluated    skip_unchanged=false
    Then The Gate Should Accept The Results
    And The Evidence Should Preserve The Subject And Results
    And The Record References Each Successful Upload

A Report From An Invalid Attempt Or With No Distinct ID Blocks Qualification
    FOR    ${id}    ${attempt}    IN
    ...    ${EMPTY}    2
    ...    101         2
    ...    abc         2
    ...    303         0
    ...    303         3
    ...    303         ${EMPTY}
        Given The Resolver Reports    qualify
        And The Smoke Results Are    cephadm=success    rook=success
        And The Client Upload    rook    ${id}    ${attempt}
        When Qualification Is Evaluated    skip_unchanged=false
        Then The Gate Should Reject The Results
    END

A Failed Upload Leaves The Other Client's Report Traceable
    Given The Resolver Reports    qualify
    And The Smoke Results Are    cephadm=failure    rook=success
    And The Client Upload    cephadm    ${EMPTY}    2
    When Qualification Is Evaluated    skip_unchanged=false
    Then The Gate Should Reject The Results
    And Only The Rook Report Is Available

Both Smoke Workflows Return Their Upload IDs And Attempts
    FOR    ${file}    ${job}    IN
    ...    cephadm_feature_smoke.yaml    CephadmFeatureSmoke
    ...    rook_image_smoke.yaml         smoke
        Given The Workflow File    ${file}
        When The Workflow Is Parsed
        Then The Client Exposes Its Uploaded Diagnostics    ${job}
    END

The Recorder Uses Outputs From The Two Client Calls
    Given The Workflow File    qualify_beta.yaml
    When The Workflow Is Parsed
    Then Each Recorded ID Comes From Its Client

*** Keywords ***
The Gate Should Accept The Results
    ${code}    ${error}=    The Gate Exit Status
    Should Be Equal As Integers    ${code}    0    ${error}

The Gate Should Reject The Results
    # jq -e returns 1 for false. A broken command must fail this test.
    ${code}    ${error}=    The Gate Exit Status
    Should Be Equal As Integers    ${code}    1    ${error}

The Evidence Should Preserve The Subject And Results
    ${subject}    ${results}=    The Qualification Inputs
    ${record}=    The Recorded Qualification
    Should Be Equal    ${record}[subject]    ${subject}
    Should Be Equal    ${record}[results]    ${results}

The Record References Each Successful Upload
    ${record}=    The Recorded Qualification
    Should End With    ${record}[run]    /attempts/2
    Should Be Equal    ${record}[reports][cephadm][artifact_id]    101
    Should Be Equal    ${record}[reports][cephadm][attempt]    1
    Should Be Equal    ${record}[reports][rook][artifact_id]    303
    Should Be Equal    ${record}[reports][rook][attempt]    2

Only The Rook Report Is Available
    ${record}=    The Recorded Qualification
    Should Be Equal    ${record}[reports][cephadm]    ${None}
    Should Be Equal    ${record}[reports][rook][artifact_id]    202

The Client Exposes Its Uploaded Diagnostics
    [Arguments]    ${name}
    ${workflow}=    The Parsed Workflow
    ${job}=    Set Variable    ${workflow}[jobs][${name}]
    ${upload}=    Evaluate    next(s for s in $job['steps'] if s.get('uses', '').startswith('actions/upload-artifact@'))
    Should Be Equal    ${upload}[id]    diagnostics
    Should Be Equal    ${job}[outputs][artifact_id]    \${{ steps.diagnostics.outputs.artifact-id }}
    Should Be Equal    ${job}[outputs][attempt]    \${{ github.run_attempt }}
    FOR    ${field}    IN    artifact_id    attempt
        Should Be Equal    ${workflow}[on][workflow_call][outputs][${field}][value]    \${{ jobs.${name}.outputs.${field} }}
    END

Each Recorded ID Comes From Its Client
    ${workflow}=    The Parsed Workflow
    ${env}=    Set Variable    ${workflow}[jobs][evidence][steps][0][env]
    FOR    ${client}    ${prefix}    IN    cephadm    CEPHADM    rook    ROOK
        Should Be Equal    ${env}[${prefix}_ID]    \${{ needs.${client}.outputs.artifact_id }}
        Should Be Equal    ${env}[${prefix}_ATTEMPT]    \${{ needs.${client}.outputs.attempt }}
    END
