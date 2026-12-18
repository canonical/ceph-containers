*** Settings ***
Documentation    Exercise the daily Edge coordinator offline, including dispatch provenance.
Library          BetaRun.py
Library          EdgeSchedule.py

*** Test Cases ***
The Daily Controller Can Dispatch But Cannot Publish Packages
    Given The Edge Workflow
    When The Scheduler Is Inspected
    Then Should Be Equal    ${workflow}[on][schedule]    ${{[dict(cron='17 10 * * *')]}}
    And Should Contain    ${workflow}[concurrency][group]    github.event_name == 'schedule' && 'scheduler'
    And Should Contain    ${workflow}[jobs][promotion-registry-tests][if]    github.event_name != 'schedule'
    And Should Contain    ${scheduler}[if]    github.event_name == 'schedule'
    And Should Be Equal    ${scheduler}[permissions]    ${{dict(contents='read', actions='write')}}
    And Should Be Equal    ${scheduler}[strategy][fail-fast]    false
    And Should Be Equal    ${scheduler}[strategy][matrix][line]    ${{['tentacle', 'squid', 'quincy']}}
    And Should Be Equal    ${scheduler}[steps][1][run]    python3 -B scripts/edge_schedule.py "$LINE"
    And Should Be Equal    ${scheduler}[steps][2][with][path]    edge-dispatch.json

Each Line Dispatches Its Own Publisher Without New Branch Inputs
    FOR    ${line}    ${branch}    IN    tentacle    main    squid    stable/squid    quincy    stable/quincy
        Given An Edge Schedule    ${line}
        When The Schedule Runs
        Then Only The Branch Publisher Is Requested    ${branch}
        And Should Be Equal    ${result}[artifact]    artifact=edge-dispatch-${line}-20261204T1017Z
        And Should Be Equal    ${result}[record][line]    ${line}
        And Should Be Equal As Integers    ${result}[record][workflow_run_id]    123
        And Should Be Equal    ${result}[record][slot]    2026-12-04T10:17:00+00:00
    END

A Push Or Manual Publication At The Previous Daily Slot Suppresses A Build
    FOR    ${event}    IN    push    workflow_dispatch
        Given An Edge Schedule    tentacle
        And A Published Edge    ${event}    2026-12-03T10:00:00Z    published=2026-12-03T10:17:00Z
        When The Schedule Runs
        Then No Publisher Is Requested    already published by push or manual run
    END

Publications Outside The Previous Daily Window Do Not Suppress A Build
    FOR    ${published}    IN    2026-12-03T10:16:59Z    2026-12-04T10:17:00Z
        Given An Edge Schedule    tentacle
        And A Published Edge    push    2026-12-03T10:00:00Z    published=${published}
        When The Schedule Runs
        Then Only The Branch Publisher Is Requested    main
    END

A Slow Previous Scheduled Publication Cannot Suppress Its Successor
    FOR    ${origin}    IN    2026-12-03T10:17:00Z    2026-12-02T10:17:00Z
        Given An Edge Schedule    tentacle
        And A Published Edge    workflow_dispatch    ${origin}
        And A Dispatch Record    ${origin}
        When The Schedule Runs
        Then Only The Branch Publisher Is Requested    main
    END

An Interrupted Record Upload Does Not Turn A Bot Dispatch Into A Manual Release
    Given An Edge Schedule    tentacle
    And A Published Edge    workflow_dispatch    2026-12-03T22:25:13Z    github-actions[bot]
    When The Schedule Runs
    Then Only The Branch Publisher Is Requested    main

An Interrupted Record Upload Does Not Duplicate A Dispatch On Retry
    Given An Edge Schedule    tentacle
    And A Build    main    workflow_dispatch    completed    github-actions[bot]
    When The Schedule Runs
    Then No Publisher Is Requested    already dispatched

A Forged Artifact Cannot Reclassify A Manual Publication
    Given An Edge Schedule    tentacle
    And A Published Edge    workflow_dispatch
    And A Dispatch Record    2026-12-03T10:17:00Z    pull_request
    When The Schedule Runs
    Then No Publisher Is Requested    already published by push or manual run

Retrying Twelve Hours Later Does Not Redispatch
    Given An Edge Schedule    tentacle
    And A Dispatch Record    2026-12-04T10:17:00Z
    And A Late Retry    2026-12-04T22:17:00Z
    When The Schedule Runs
    Then No Publisher Is Requested    already dispatched

A Delayed Schedule Keeps Its Original Window Across A Year Boundary
    Given An Edge Schedule    squid    2027-01-01T00:09:13Z
    When The Schedule Runs
    Then Only The Branch Publisher Is Requested    stable/squid
    And Should Be Equal    ${result}[artifact]    artifact=edge-dispatch-squid-20261231T1017Z

A Retry Cannot Take Over A Later Slot
    Given An Edge Schedule    squid
    And A Late Retry    2026-12-05T10:17:00Z
    When The Schedule Runs
    Then No Publisher Is Requested    skipped stale schedule

Active Builds Suppress Dispatch Only On Their Own Branch
    FOR    ${state}    IN    queued    pending    in_progress
        Given An Edge Schedule    squid
        And A Build    stable/squid    workflow_dispatch    ${state}
        When The Schedule Runs
        Then No Publisher Is Requested    build already active
    END

Older Receipts And Finished Builds Without Publication Do Not Suppress Dispatch
    Given An Edge Schedule    tentacle    2026-12-05T10:19:03Z
    And A Published Edge    push
    And A Build    main    push    completed
    And A Build    main    schedule    in_progress
    And A Build    stable/quincy    push    queued
    When The Schedule Runs
    Then Only The Branch Publisher Is Requested    main

An Untrusted Receipt Cannot Prove Edge Was Published
    Given An Edge Schedule    tentacle
    And A Published Edge    push
    And An Untrusted Receipt
    When The Schedule Is Attempted
    Then Dispatch Is Refused    invalid or withdrawn edge inventory receipt

An Arbitrary Branch Cannot Be Dispatched
    Given An Edge Schedule    other
    When The Schedule Is Attempted
    Then Dispatch Is Refused    Edge scheduling requires the canonical main schedule

*** Keywords ***
The Edge Workflow
    ${workflow}=    Load Workflow    publish_edge
    VAR    ${workflow}    ${workflow}    scope=TEST

The Scheduler Is Inspected
    VAR    ${scheduler}    ${workflow}[jobs][schedule]    scope=TEST

The Schedule Runs
    ${result}=    Run Edge Scheduler
    VAR    ${result}    ${result}    scope=TEST

The Schedule Is Attempted
    ${status}    ${error}=    Run Keyword And Ignore Error    Run Edge Scheduler
    VAR    ${status}    ${status}    scope=TEST
    VAR    ${error}    ${error}    scope=TEST

Dispatch Is Refused
    [Arguments]    ${reason}
    Should Be Equal    ${status}    FAIL
    Should Contain    ${error}    ${reason}
    ${requests}=    Requested Dispatches
    Should Be Empty    ${requests}

Only The Branch Publisher Is Requested
    [Arguments]    ${branch}
    ${command}=    Create List    gh    api    --method    POST    -H    X-GitHub-Api-Version: 2026-03-10
    ...    repos/canonical/ceph-containers/actions/workflows/publish_edge.yaml/dispatches    -f    ref=${branch}
    Should Be Equal    ${result}[posts]    ${{[$command]}}
    Should Contain    ${result}[summary]    dispatched [#123]

No Publisher Is Requested
    [Arguments]    ${reason}
    Should Be Empty    ${result}[posts]
    Should Be Empty    ${result}[artifact]
    Should Contain    ${result}[summary]    ${reason}
