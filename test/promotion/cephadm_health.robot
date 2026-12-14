*** Settings ***
Documentation    Exercise the live Cephadm health decision without provisioning VMs.
Resource         ../robot/cephadm_health.resource
Library          Collections

*** Test Cases ***
Temporary Clock Skew, Stale Service Records And Recovery May Converge
    Given the cluster reports    HEALTH_WARN    MON_CLOCK_SKEW    PG_DEGRADED    CEPHADM_STRAY_DAEMON
    When Robot evaluates health with a clean follow-up available
    Then the health check passes after two samples

Persistent Clock Skew Or Stray Daemons Block Qualification
    FOR    ${id}    IN    MON_CLOCK_SKEW    CEPHADM_STRAY_DAEMON
        Given the cluster reports    HEALTH_WARN    ${id}
        When Robot evaluates health at the deadline
        Then the health check fails immediately with    ${id}
    END

Unexpected Warnings And Errors Cannot Be Retried Away
    FOR    ${status}    ${check}    IN
    ...    HEALTH_WARN    OSD_NEARFULL
    ...    HEALTH_ERR     PG_AVAILABILITY
    ...    HEALTH_WARN    RECENT_CRASH
    ...    HEALTH_WARN    RECENT_MGR_MODULE_CRASH
    ...    HEALTH_OK      RECENT_MGR_MODULE_CRASH
        Given the cluster reports    ${status}    ${check}
        When Robot evaluates health with a clean follow-up available
        Then the health check fails immediately with    ${check}
    END

A Healthy Cluster With Archived Crashes Fails Qualification
    Given the cluster reports    HEALTH_OK
    And Set To Dictionary    ${first}    crashes=${48}
    When Robot evaluates health with a clean follow-up available
    Then the health check fails immediately with    Ceph recorded crashes

A Local Crash Awaiting Upload Fails Qualification
    Given the cluster reports    HEALTH_OK
    And Set To Dictionary    ${first}    crash_hosts=${{ ["seed"] }}
    When Robot evaluates health with a clean follow-up available
    Then the health check fails immediately with    Found local crash dumps

Missing Crash Evidence Fails Qualification
    Given the cluster reports    HEALTH_OK
    And Remove From Dictionary    ${first}    crashes
    When Robot evaluates health with a clean follow-up available
    Then the health check fails immediately with    crashes

*** Keywords ***
The cluster reports
    [Arguments]    ${status}    @{checks}
    ${empty}=    Create List
    ${report}=    Create Dictionary    status=${status}    checks=${checks}    crashes=${0}    crash_hosts=${empty}
    VAR    ${first}    ${report}    scope=TEST
    VAR    ${reads}    ${0}    scope=TEST

Read Cephadm Health Sample
    VAR    ${reads}    ${{ $reads + 1 }}    scope=TEST
    IF    $reads == 1    RETURN    ${first}
    ${empty}=    Create List
    ${healthy}=    Create Dictionary    status=HEALTH_OK    checks=${empty}    crashes=${0}    crash_hosts=${empty}
    RETURN    ${healthy}

Robot evaluates health with a clean follow-up available
    Evaluate health    5

Robot evaluates health at the deadline
    Evaluate health    0

Evaluate health
    [Arguments]    ${window}
    ${result}    ${detail}=    Run Keyword And Ignore Error    Run health check    ${window}
    VAR    ${result}    ${result}    scope=TEST
    VAR    ${detail}    ${detail}    scope=TEST

Run health check
    [Arguments]    ${window}
    Cephadm health is sampled after the feature tests    ${window}    0
    The cluster is healthy and no crashes were recorded

The health check passes after two samples
    Should Be Equal    ${result}    PASS    ${detail}
    Should Be Equal As Integers    ${reads}    2

The health check fails immediately with
    [Arguments]    ${expected}
    Should Be Equal    ${result}    FAIL
    Should Contain    ${detail}    ${expected}
    Should Be Equal As Integers    ${reads}    1
