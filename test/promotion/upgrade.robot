*** Settings ***
Documentation    Exercise the Cephadm rolling upgrade without VMs or a registry.
Library          ../robot/CephadmSteps.py
Library          ../robot/CandidateUpgrade.py
Library          UpgradeFixture.py

*** Variables ***
${REPO}       192.0.2.1:5000/canonical/ceph
${STABLE}     ${{ $REPO + "@sha256:" + "a" * 64 }}
${DIGEST}     ${{ "sha256:" + "b" * 64 }}
${BETA}       ghcr.io/canonical/ceph@${DIGEST}
${MIRROR}     ${REPO}@${DIGEST}

*** Test Cases ***
Stable Upgrades To The Exact Mirrored Beta Digest
    FOR    ${line}    IN    tentacle    squid    quincy
        ${cluster}    ${commands}=    Given A Stable Cluster    ${line}    ${STABLE}    ${BETA}    ${MIRROR}
        When The Upgrade Is Attempted    ${BETA}
        Then Should Be Equal    ${cluster.image}    ${MIRROR}
        And Should Contain    ${commands}    ${{("copy", "docker://" + $BETA, "docker://" + $MIRROR)}}
        And Should Contain    ${commands}    ${{("orch", "upgrade", "start", "--image", $MIRROR)}}
        And Should Contain    ${commands}    ${{("config", "dump", "--format=json")}}
    END

An Incomplete Upgrade Cannot Replace The Stable Image
    FOR    ${fault}    ${reason}    IN
    ...    wrong-image      ended before setting the target image
    ...    masked           ended before setting the target image
    ...    paused           upgrade paused or failed
    ...    wrong-target     upgrade reported an unexpected target
    ...    stale-daemons     Daemon is not using the candidate image
    ...    missing-daemon    Core daemons are not ready
    ...    quorum            Expected three monitors in quorum
    ...    osd-down          Expected three OSDs up and in
        FOR    ${line}    IN    tentacle    squid    quincy
            ${cluster}    ${commands}=    Given A Stable Cluster    ${line}    ${STABLE}    ${BETA}    ${MIRROR}    ${fault}
            When Run Keyword And Expect Error    *${reason}*    The Upgrade Is Attempted    ${BETA}
            Then Should Be Equal    ${cluster.image}    ${STABLE}
        END
    END
