// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @title WaterCoopQuotaRegistry - TunicChain-Sovereign (DS2 2026-2027, Track 1)
/// @notice Anchors privacy-preserving proofs that a GDA plot's water draw stays within its
///         ecological quota (w_i <= Q_max). The plot id, GPS position, crop yield and exact
///         allocation never touch the chain: only a salted SHA-256 commitment, a hash-chain
///         range commitment/proof, the public quota, the governorate and the agent thread id.
///
///   opening commitment  C  = sha256(abi.encodePacked(nodeId, allocUnits, quotaUnits, salt))
///   range commitment    RC = H^(bound - alloc)(seed),  seed = sha256(abi.encodePacked(salt, "range-seed"))
///   range proof         P  = H^(quota - alloc)(seed)   -> verified on-chain: H^(bound - quota)(P) == RC
contract WaterCoopQuotaRegistry {
    uint256 public constant MAX_CHAIN = 50_000;

    struct VerifiedSettlement {
        bytes32 zkCommitmentHash;
        bytes32 rangeCommitment;
        string governorate;
        string agentThreadId;
        uint256 maxQuotaUnits;
        uint256 boundUnits;
        uint256 timestamp;
        address verifierAgent;
        bool valveOpened;
    }

    address public owner;
    mapping(address => bool) public isAgent;
    mapping(bytes32 => VerifiedSettlement) public settlements;
    bytes32[] public settlementHashes;
    mapping(string => uint256) public settlementsPerGovernorate;

    event AgentAuthorized(address indexed agent, bool allowed);
    event SettlementAnchored(
        bytes32 indexed zkCommitmentHash,
        string governorate,
        string agentThreadId,
        uint256 maxQuotaUnits,
        uint256 timestamp
    );
    /// @notice consumed by the field valve controller / n8n bridge (pseudonymous: keyed by commitment)
    event ValveCommand(bytes32 indexed zkCommitmentHash, bool open);

    modifier onlyOwner() {
        require(msg.sender == owner, "not owner");
        _;
    }

    modifier onlyAgent() {
        require(isAgent[msg.sender], "caller is not an authorised AGENT_SERVICE");
        _;
    }

    constructor() {
        owner = msg.sender;
        isAgent[msg.sender] = true;
        emit AgentAuthorized(msg.sender, true);
    }

    function setAgent(address agent, bool allowed) external onlyOwner {
        isAgent[agent] = allowed;
        emit AgentAuthorized(agent, allowed);
    }

    // ------------------------------------------------------------------ ZK path (private allocation)
    function anchorZKSettlement(
        bytes32 _zkCommitmentHash,
        bytes32 _rangeCommitment,
        bytes32 _rangeProof,
        string calldata _governorate,
        string calldata _agentThreadId,
        uint256 _maxQuotaUnits,
        uint256 _boundUnits
    ) external onlyAgent {
        require(settlements[_zkCommitmentHash].timestamp == 0, "Commitment already anchored");
        require(
            verifyRangeProof(_rangeCommitment, _rangeProof, _maxQuotaUnits, _boundUnits),
            "Quota breach rejected by smart contract"
        );
        _store(_zkCommitmentHash, _rangeCommitment, _governorate, _agentThreadId, _maxQuotaUnits, _boundUnits);
    }

    // ------------------------------------------------------------------ spec Listing 4 path (public allocation)
    function anchorPublicSettlement(
        bytes32 _zkCommitmentHash,
        string calldata _governorate,
        string calldata _agentThreadId,
        uint256 _allocatedUnits,
        uint256 _maxQuotaUnits
    ) external onlyAgent {
        require(_allocatedUnits <= _maxQuotaUnits, "Quota breach rejected by smart contract");
        require(settlements[_zkCommitmentHash].timestamp == 0, "Commitment already anchored");
        _store(_zkCommitmentHash, bytes32(0), _governorate, _agentThreadId, _maxQuotaUnits, _maxQuotaUnits);
    }

    function _store(
        bytes32 c,
        bytes32 rc,
        string calldata gov,
        string calldata threadId,
        uint256 quota,
        uint256 bound
    ) internal {
        settlements[c] = VerifiedSettlement({
            zkCommitmentHash: c,
            rangeCommitment: rc,
            governorate: gov,
            agentThreadId: threadId,
            maxQuotaUnits: quota,
            boundUnits: bound,
            timestamp: block.timestamp,
            verifierAgent: msg.sender,
            valveOpened: true
        });
        settlementHashes.push(c);
        settlementsPerGovernorate[gov] += 1;
        emit SettlementAnchored(c, gov, threadId, quota, block.timestamp);
        emit ValveCommand(c, true);
    }

    // ------------------------------------------------------------------ verification
    function verifyRangeProof(bytes32 rc, bytes32 proof, uint256 quota, uint256 bound) public pure returns (bool) {
        if (quota > bound || bound > MAX_CHAIN) return false;
        bytes32 x = proof;
        for (uint256 i = 0; i < bound - quota; i++) {
            x = sha256(abi.encodePacked(x));
        }
        return x == rc;
    }

    /// @notice Auditor-side opening: given the private witness (shared off-chain with the Regional
    ///         GDA Auditor) check it matches what the agent anchored. Read-only, costs no gas via eth_call.
    function verifyOpening(
        bytes32 c,
        string calldata nodeId,
        uint256 allocUnits,
        uint256 quotaUnits,
        bytes32 salt
    ) external view returns (bool commitmentOk, bool rangeOk, bool withinQuota) {
        VerifiedSettlement storage s = settlements[c];
        commitmentOk = s.timestamp != 0 && sha256(abi.encodePacked(nodeId, allocUnits, quotaUnits, salt)) == c;
        withinQuota = allocUnits <= quotaUnits && quotaUnits == s.maxQuotaUnits;
        if (s.rangeCommitment == bytes32(0)) {
            rangeOk = commitmentOk;
        } else if (allocUnits <= s.boundUnits) {
            bytes32 x = sha256(abi.encodePacked(salt, "range-seed"));
            for (uint256 i = 0; i < s.boundUnits - allocUnits; i++) {
                x = sha256(abi.encodePacked(x));
            }
            rangeOk = x == s.rangeCommitment;
        }
    }

    function getSettlement(bytes32 c) external view returns (VerifiedSettlement memory) {
        return settlements[c];
    }

    function settlementCount() external view returns (uint256) {
        return settlementHashes.length;
    }
}
