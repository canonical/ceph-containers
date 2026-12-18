*** Settings ***
Documentation    Check decisions at the Actions boundary without a cluster or package access.
Library          Collections
Library          OperatingSystem
Library          Process
Library          BetaRun.py

*** Test Cases ***
Retired Publishers Cannot Compete For The Same Tags
    Given Directory Should Exist    ${CURDIR}/../../.github/workflows
    When The Publisher Names Are Listed
    Then Should Not Contain    ${files}    promote_tentacle_beta.yaml
    And Should Not Contain    ${files}    publish_release.yaml
    And Should Not Contain    ${files}    publish_hotfix.yaml

The Edge Publisher Requires Admission And A Read Only Preflight
    Given The Workflow    publish_edge
    When The Workflow Is Loaded
    Then Should Be Equal    ${workflow}[on][push][branches]    ${{['main']}}
    And Should Be Equal    ${jobs}[release_to_registry][needs]    promotion-registry-tests
    And Should Be Equal    ${jobs}[admit][needs]    release_to_registry
    And Dictionary Should Not Contain Key    ${jobs}[admit]    if
    And Dictionary Should Not Contain Key    ${jobs}[release_to_registry]    if
    ${publish}=    Evaluate    next(s for s in $jobs['admit']['steps'] if s.get('id') == 'publish')
    And Should Be Equal    ${publish}[env][DIGEST]    \${{ needs.release_to_registry.outputs.digest }}
    And Should Be Equal    ${jobs}[publish_receipt][needs]    admit
    And Should Be Equal    ${jobs}[promotion-registry-tests][permissions]    ${{dict(contents='read')}}
    And Should Be Equal    ${workflow}[concurrency][cancel-in-progress]    false

Pull Requests Validate The Workflow Without Registry Write Access
    Given The Workflow    build_and_test
    When The Workflow Is Loaded
    Then Dictionary Should Contain Key    ${workflow}[on]    pull_request
    And Should Be Equal    ${jobs}[promotion-registry-tests][uses]    ./.github/workflows/tentacle_promotion_registry_tests.yaml
    And Should Be Equal    ${jobs}[promotion-registry-tests][permissions]    ${{dict(contents='read')}}
    And Dictionary Should Not Contain Key    ${jobs}[promotion-registry-tests]    if

Actions Groups The Beta Release Separately From CI And Shared Workflows
    FOR    ${file}    ${group}    IN
    ...    promote_beta                          Release 02
    ...    build_and_test                        CI
    ...    cla-check                             CI
    ...    cephadm_feature_smoke                 Manual
    ...    beta_line                             Shared
    ...    tentacle_promotion_registry_tests     Shared
        Given The Workflow    ${file}
        When The Workflow Is Loaded
        Then Should Start With    ${workflow}[name]    ${group} ·${SPACE}
    END

Beta Checks All Releases Daily At 18:47 IST And Manual Runs Default To Read Only
    Given The Workflow    promote_beta
    When The Workflow Is Loaded
    Then Should Be Equal    ${workflow}[on][schedule]    ${{[dict(cron='17 13 * * *')]}}
    And Should Be Equal    ${workflow}[on][workflow_dispatch][inputs][dry_run][default]    true
    And Should Be Equal    ${jobs}[release][with][dry_run]    \${{ github.event_name == 'workflow_dispatch' && inputs.dry_run }}
    And Should Be Equal    ${jobs}[release][with][line]    \${{ matrix.line }}
    And Should Be Equal    ${jobs}[release][strategy][fail-fast]    false
    And Should Be Equal    ${jobs}[release][needs]    preflight
    FOR    ${line}    IN    tentacle    squid    quincy
        And List Should Contain Value    ${workflow}[on][workflow_dispatch][inputs][line][options]    ${line}
        And Should Contain    ${jobs}[release][strategy][matrix][line]    "${line}"
    END

Only Dry Runs Exercise Both Clusters When Edge Already Matches Beta
    Given The Workflow    beta_line
    When The Workflow Is Loaded
    Then Should Be Equal    ${jobs}[cephadm][if]    inputs.dry_run || needs.resolve.outputs.state == 'qualify'
    And Should Be Equal    ${jobs}[rook][if]    ${jobs}[cephadm][if]
    And Should Contain    ${jobs}[record][if]    (${jobs}[cephadm][if])
    And Should Contain    ${jobs}[publish][if]    needs.resolve.outputs.state == 'qualify'
    And Should Contain    ${jobs}[publish][if]    !inputs.dry_run

Beta Summaries Distinguish A Skipped Publication From A Forced Rehearsal
    Given The Workflow    beta_line
    And The Workflow Is Loaded
    FOR    ${dry_run}    ${decision}    IN
    ...    false    Skipped tests and publication
    ...    true     Test both clusters without publishing
        ${summary}=    When Matching Beta Digests Are Summarized    ${dry_run}
        Then Should Contain    ${summary}    ${decision}
        And Should Contain    ${summary}    tentacle
        And Should Contain X Times    ${summary}    sha256:    2
    END

Only The Writer Can Change Packages After Both Tests Pass
    Given The Workflow    beta_line
    When The Workflow Is Loaded
    Then Dictionary Should Contain Key    ${workflow}[on]    workflow_call
    And Dictionary Should Not Contain Key    ${workflow}[on]    workflow_dispatch
    And Should Be Equal    ${jobs}[publish][permissions][packages]    write
    And Should Contain    ${jobs}[publish][if]    !inputs.dry_run
    And Should Contain    ${jobs}[publish][concurrency][group]    inputs.line
    And Should Be Equal    ${jobs}[publish][concurrency][cancel-in-progress]    false
    FOR    ${client}    IN    cephadm    rook
        ${test}=    Evaluate    next(s for s in $jobs[$client]['steps'] if s.get('id') == 'test')
        And Should Be Equal    ${test}[env][IMAGE]    \${{ needs.resolve.outputs.image }}
    END
    FOR    ${job}    IN    resolve    cephadm    rook    record
        And List Should Contain Value    ${jobs}[publish][needs]    ${job}
        And Should Contain    ${jobs}[publish][if]    needs.${job}.result == 'success'
        ${access}=    Evaluate    $jobs[$job].get('permissions', $workflow['permissions'])
        And Should Not Contain    ${{list($access.values())}}    write
    END

A Qualification Record Retains Both Client Attempts Without Writing Tags
    Given A Scheduled Beta Run    tentacle
    When The Qualification Is Recorded
    Then Should Be Equal    ${record}[reports][cephadm][attempt]    1
    And Should Be Equal    ${record}[reports][rook][attempt]    2
    And Should Be Equal    ${record}[subject][digest]    ${record}[reports][rook][digest]
    And Should Be Equal    ${record}[subject][digest]    ${record}[reports][cephadm][digest]
    And Only These Tags Changed

A Scheduled Retry Writes Only The Selected Release And Links Its Original Reports
    FOR    ${line}    IN    tentacle    squid    quincy
        Given A Scheduled Beta Run    ${line}
        When Publication Is Attempted
        Then Should Be Equal    ${status}    PASS    ${result}
        And Should Be Equal    ${result}[qualification][attempt]    2
        And Should Be Equal    ${result}[attempt]    3
        And Should Be Equal    ${result}[mode]    written
        IF    $line == 'quincy'
            And Only These Tags Changed    quincy-beta
        ELSE
            And Only These Tags Changed    ${line}-beta-amd64    ${line}-beta
        END
    END

An Unsuccessful Client Or Untrustworthy Report Prevents Publication
    FOR    ${field}    ${value}    ${reason}    IN
    ...    cephadm.result       failure     both clients must pass
    ...    rook.result          cancelled   both clients must pass
    ...    rook.digest          wrong       invalid rook report
    ...    cephadm.artifact_id  ${EMPTY}    invalid cephadm report
    ...    rook.artifact_id     11          invalid rook report
    ...    rook.attempt         3           invalid rook report
    ...    record.result        failure     invalid qualification attempt
    ...    record.attempt       4           invalid qualification attempt
    ...    saved                wrong       qualification differs
    ...    expired              11          inconsistent artifact
    ...    expired              22          inconsistent artifact
    ...    expired              33          inconsistent artifact
    ...    DRY_RUN              true        publication requires a live run
    ...    GITHUB_REF           other       publication requires a live run
    ...    GITHUB_EVENT_NAME    push        publication requires a live run
    ...    LINE                 quincy      unexpected release
        Given A Scheduled Beta Run    squid
        And Change The Run    ${field}    ${value}
        When Publication Is Attempted
        Then Publication Was Refused    ${reason}
        And Only These Tags Changed
    END

Edge Advancing After The Platform Write Leaves The Second Alias Untouched
    FOR    ${line}    IN    tentacle    squid
        Given A Scheduled Beta Run    ${line}
        And Change The Run    drift    after-platform-write
        When Publication Is Attempted
        Then Publication Was Refused    edge changed since resolution
        And Only These Tags Changed    ${line}-beta-amd64
    END

Candidate Checks The Calendar Before Running Independent Releases
    Given The Workflow    qualify_candidate
    When The Workflow Is Loaded
    Then Should Start With    ${workflow}[name]    Release 03 ·
    And Should Be Equal    ${workflow}[on][schedule][0][cron]    17 16 * * *
    And Should Be Equal    ${workflow}[on][workflow_dispatch][inputs][dry_run][default]    true
    And Should Contain    ${jobs}[plan][if]    refs/heads/main
    And Should Be Equal    ${jobs}[release][if]    needs.plan.outputs.lines != '[]'
    And Should Be Equal    ${jobs}[release][strategy][fail-fast]    false
    And Should Be Equal    ${jobs}[release][uses]    ./.github/workflows/candidate_line.yaml
    And Should Be Equal    ${jobs}[release][with][dry_run]    \${{ github.event_name == 'workflow_dispatch' && github.event.inputs.dry_run != 'false' }}
    And Should Contain    ${jobs}[release][concurrency][group]    github.event_name == 'schedule' && 'scheduled' || github.run_id
    And Should Be Equal    ${jobs}[release][concurrency][cancel-in-progress]    false

Matching Digests Cannot Reserve The Candidate Soak Runner
    Given The Workflow    candidate_line
    When The Workflow Is Loaded
    Then Should Start With    ${workflow}[name]    Shared ·
    And Should Be Equal    ${{list($workflow['on'])}}    ${{['workflow_call']}}
    And Should Be Equal    ${workflow}[permissions]    ${{dict(contents='read', actions='read')}}
    And Should Be Equal    ${jobs}[resolve][runs-on]    ubuntu-24.04
    And Should Be Equal    ${jobs}[qualify][needs]    resolve
    And Should Be Equal    ${jobs}[qualify][if]    needs.resolve.outputs.state == 'qualify'
    And Should Be Equal    ${jobs}[qualify][runs-on]    self-hosted-linux-amd64-noble-large
    And Should Be Equal As Integers    ${jobs}[qualify][timeout-minutes]    540
    ${upload}=    Evaluate    next(s for s in $jobs['qualify']['steps'] if s.get('id') == 'report')
    And Should Be Equal    ${upload}[with][name]    \${{ inputs.line }}-candidate-\${{ github.run_id }}-\${{ github.run_attempt }}

A Rehearsal Rechecks The Same Evidence Without Registry Write Access
    Given The Workflow    candidate_line
    When The Workflow Is Loaded
    Then Should Be Equal    ${jobs}[verify][needs]    qualify
    And Should Be Equal    ${jobs}[verify][if]    inputs.dry_run && needs.qualify.result == 'success'
    And Should Be Equal    ${workflow}[permissions]    ${{dict(contents='read', actions='read')}}
    And Dictionary Should Not Contain Key    ${jobs}[verify]    permissions
    ${check}=    Set Variable    ${jobs}[verify][steps][-1]
    ${write}=    Evaluate    next(s for s in $jobs['publish']['steps'] if '--publish' in s.get('run', ''))
    And Should Be Equal    ${check}[env]    ${write}[env]
    And Should Be Equal    ${check}[env][ARTIFACT_ID]    \${{ needs.qualify.outputs.artifact_id }}
    And Should Be Equal    ${check}[run]    python3 -B scripts/promote_candidate.py "$LINE" "$ARTIFACT_ID" "$QUALIFICATION_ATTEMPT"
    And Should Be Equal    ${write}[run]    ${check}[run] --publish
    And Should Not Contain    ${{str($jobs['verify']['steps'])}}    docker/login-action

Only A Successful Non Rehearsal Can Write Candidate Under The Beta Lock
    Given The Workflow    candidate_line
    When The Workflow Is Loaded
    Then Should Be Equal    ${jobs}[publish][permissions][packages]    write
    And Should Be Equal    ${jobs}[publish][runs-on]    ubuntu-24.04
    And Should Contain    ${jobs}[publish][if]    !inputs.dry_run
    And Should Contain    ${jobs}[publish][if]    refs/heads/main
    And Should Contain    ${jobs}[publish][if]    needs.resolve.outputs.state == 'qualify'
    ${beta}=    Load Workflow    beta_line
    And Should Be Equal    ${jobs}[publish][concurrency]    ${beta}[jobs][publish][concurrency]
    FOR    ${job}    IN    resolve    qualify
        And Dictionary Should Not Contain Key    ${jobs}[${job}]    permissions
        And List Should Contain Value    ${jobs}[publish][needs]    ${job}
        And Should Contain    ${jobs}[publish][if]    needs.${job}.result == 'success'
    END

*** Keywords ***
The Publisher Names Are Listed
    ${files}=    List Files In Directory    ${CURDIR}/../../.github/workflows
    VAR    ${files}    ${files}    scope=TEST

The Qualification Is Recorded
    ${record}=    Run The Beta Command    record
    VAR    ${record}    ${record}    scope=TEST

The Workflow
    [Arguments]    ${name}
    VAR    ${name}    ${name}    scope=TEST

The Workflow Is Loaded
    ${workflow}=    Load Workflow    ${name}
    VAR    ${workflow}    ${workflow}    scope=TEST
    VAR    ${jobs}    ${workflow}[jobs]    scope=TEST

Matching Beta Digests Are Summarized
    [Arguments]    ${dry_run}
    ${step}=    Evaluate    next(s for s in $jobs['resolve']['steps'] if s.get('name') == 'Summarize the Beta decision')
    ${digest}=    Set Variable    ${{'sha256:' + 'a' * 64}}
    ${result}=    Run Process    bash    -eu    -c    ${step}[run]
    ...    env:GITHUB_STEP_SUMMARY=/dev/stdout    env:LINE=tentacle
    ...    env:EDGE=${digest}    env:BETA=${digest}    env:STATE=no-change    env:DRY_RUN=${dry_run}
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    RETURN    ${result.stdout}

Publication Is Attempted
    ${status}    ${result}=    Run Keyword And Ignore Error    Run The Beta Command
    VAR    ${status}    ${status}    scope=TEST
    VAR    ${result}    ${result}    scope=TEST

Publication Was Refused
    [Arguments]    ${reason}
    Should Be Equal    ${status}    FAIL
    Should Contain    ${result}    ${reason}

Only These Tags Changed
    [Arguments]    @{expected}
    ${tags}=    Observed Writes
    Should Be Equal    ${tags}    ${expected}
