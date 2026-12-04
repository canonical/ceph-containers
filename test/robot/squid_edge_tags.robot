*** Settings ***
Documentation    Registry contract for scripts/tag-squid-edge. Use a disposable, pre-seeded localhost repository.
Library          Process

*** Variables ***
${REPO}          ${EMPTY}

*** Test Cases ***
Edge Aliases Advance Without Losing Either Revision
    Should Match Regexp    ${REPO}    ^localhost:[0-9]+/[a-z0-9/-]+$
    ${a}=    Digest Of    rev-a
    ${b}=    Digest Of    rev-b
    Should Not Be Equal    ${a}    ${b}
    FOR    ${digest}    IN    ${a}    ${b}
        ${result}=    Run Process    bash    ${CURDIR}/../../scripts/tag-squid-edge    ${REPO}    ${digest}    amd64
        Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
        FOR    ${tag}    IN    squid-edge-amd64    squid-edge
            ${actual}=    Digest Of    ${tag}
            Should Be Equal    ${actual}    ${digest}
        END
    END
    ${tags}=    Run Process    crane    ls    ${REPO}
    Should Be Equal As Integers    ${tags.rc}    0
    Should Not Contain    ${tags.stdout}    dev-edge
    Should Not Contain    ${tags.stdout}    latest
    Should Not Contain    ${tags.stdout}    tentacle
    ${old}=    Digest Of    rev-a
    ${new}=    Digest Of    rev-b
    Should Be Equal    ${old}    ${a}
    Should Be Equal    ${new}    ${b}

*** Keywords ***
Digest Of
    [Arguments]    ${tag}
    ${result}=    Run Process    crane    digest    ${REPO}:${tag}
    Should Be Equal As Integers    ${result.rc}    0    ${result.stderr}
    RETURN    ${result.stdout}
