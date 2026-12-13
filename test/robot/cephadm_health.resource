*** Keywords ***
Cephadm health is sampled after the feature tests
    [Arguments]    ${window}=180    ${interval}=10
    # Removed test services can remain in the manager's daemon cache.
    # Only retry clock convergence, PG recovery and stale service records.
    # Never let a later clean sample erase an observed crash or unknown check.
    ${deadline}=    Evaluate    time.monotonic() + float($window)    time
    WHILE    True    limit=5 minutes
        ${sample}=    Read Cephadm Health Sample
        VAR    ${final_health}    ${sample}    scope=TEST
        IF    $sample["crashes"] or $sample["crash_hosts"] or $sample["status"] != "HEALTH_WARN"    BREAK
        IF    not $sample["checks"] or set($sample["checks"]) - {"MON_CLOCK_SKEW", "PG_AVAILABILITY", "PG_DEGRADED", "CEPHADM_STRAY_DAEMON"}    BREAK
        ${remaining}=    Evaluate    ${deadline} - time.monotonic()    time
        IF    $remaining <= 0    BREAK
        Sleep    ${{ min(float($interval), $remaining) }}
    END

The cluster is healthy and no crashes were recorded
    Should Be Equal As Integers    ${final_health}[crashes]    0    Ceph recorded crashes. See ceph-crashes.json and ${final_health}
    Should Be Empty    ${final_health}[crash_hosts]    Found local crash dumps on ${final_health}[crash_hosts]
    Should Be Equal    ${final_health}[status]    HEALTH_OK    Cephadm health did not converge. Final sample was ${final_health}
    Should Be Empty    ${final_health}[checks]    Unresolved Ceph checks ${final_health}[checks]
