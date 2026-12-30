# ActionMod
## Character Interaction Framework — Development Plan

Version: 0.1  
Initial Target: Arknights: Endfield  
Primary Language: C++17 / C#  
Game Plugin Framework: ApplepieManager  
Perception: Google MediaPipe

## Current prototype

**F8 stays read-only** and records 120 frames. The [bone map](captures/Rigs.json) covers four observed operators. One operator has live right-arm proof in the field and in photo mode. On 0.0.17 all 1,223 applied frames reached both CPU skin palettes and were restored, including the 49 frames in an interrupted take. A late gather on 0.0.16 still limits the claim. See the [timing report](SKELETON-TIMING-REPORT.md) and [verified trajectories](captures/ArmView.html).

1. Open [ArmStudio.bat](ArmStudio.bat) to edit a JSON action or import a continuous AMR1 trajectory such as [landmark-wave.amr](actions/landmark-wave.amr). Drag the blue targets, change gain or timing, preview the elbow and wrist, and save a new JSON. The preview is offline.
2. Choose 1–6 takes and **实机播放一次** or the corresponding repeat button. Refocus the game within 20 seconds. [ArmWave.bat](ArmWave.bat) plays one high wave. To capture three takes, [ArmTake.bat](ArmTake.bat) prepares the arm, then waits up to 60 seconds for F6 in the foreground. It does not record video or consume the key. The equivalent command is `python ArmSession.py --once actions/high-wave.json --repeat 3 --cue`. Omit `--cue` to start immediately after preparation. The first run checks passive observation, pulse, blend and steering. Subsequent runs can reuse a verified steering trial. After switching operators, take a new F8 capture.
3. `python ArmTest.py check` audits the last capture. On 0.0.17, an explicit play can reuse the latest fully verified 120-frame passive capture. It previews the clip before the calibration pulse and again after steering. F8 alone never requests a pulse. A failed proof stops playback. NumPad 0 requests a fade during steering. The original animation continues and drives the baseline throughout.
4. For local numeric input on 0.0.17, verify a full shoulder clip first, then run `python ArmStream.py --shoulder --recording actions/landmark-wave.amr`. [The callback example](tests/stream_wave.py) also tests mirrored Pose Landmarker results. Run with `--mirrored` offline, add `--live` for one live take. The sample uses synthetic landmarks. The tools never start a camera.
5. To replay a missed take, use **打开动作** and select the completed `captures/F8-*.log`. Fixed actions recover their original keys. An AMR2 take is fit from filtered shoulder targets with a 2% arm-length limit on target and replayed wrist error. Save as a new JSON before playing. A passive, withdrawn or interrupted take is ineligible. The CLI equivalent is `python PoseClip.py captures/F8-20261226-205431-6948-31.log my-take.json`.

---

# 1. Project Objective

Build a data-driven character interaction framework that allows game characters to react to real-world player movements and gestures.

The framework should support:

- Runtime character skeleton discovery.
- Localized IK and animation overlays.
- Predefined interaction sequences.
- Original character voice playback where supported.
- Webcam-based player gesture recognition.
- Replaceable Character Packs.
- Optional AI-based interaction intent classification.

The framework must not require replacing the game's original animation system.

Original character animations should continue running whenever possible.

AI should select and coordinate predefined character behaviors rather than generate arbitrary character animations or dialogue.

# 2. Architecture

Separate the project into four major components.

## 2.1 Game Adapter

Initial implementation: ApplepieManager C++ plugin.

Responsibilities:

- Game lifecycle integration.
- Character discovery.
- Skeleton mapping.
- Animation and IK integration.
- Character voice dispatch.
- Runtime resource restoration.
- Game-version compatibility.

The game adapter must remain replaceable.

## 2.2 Interaction Runtime

Responsibilities:

- Interaction state machine.
- Action sequencing.
- Animation blending.
- IK target management.
- Interruptions and cancellation.
- Cooldown management.
- Character behavior constraints.

This component should not depend on Endfield-specific classes.

## 2.3 Perception Runtime

Initial implementation:

- Python
- OpenCV
- MediaPipe

Responsibilities:

- Hand tracking.
- Pose tracking.
- Gesture recognition.
- Player movement classification.
- Target position estimation.

Communication with the game adapter should use a documented IPC protocol.

The current AMR1 transport is a local, per-trial Windows shared memory page. The reader samples once per game frame.

## 2.4 Character Pack

A declarative configuration system.

Responsibilities:

- Character skeleton mappings.
- Personality constraints.
- Interaction presets.
- Motion references.
- Original voice references.
- Expression mappings.
- Behavior weights and cooldowns.

Use versioned JSON with schema validation.

---

# 3. Development Phases

## Phase 0 — Environment and Plugin Integration

Status: Basic SDK test reported as passed.

Tasks:

- Verify ApplepieManager SDK integration.
- Verify plugin loading.
- Verify enable/disable lifecycle.
- Verify configuration access.
- Establish logging and error reporting.
- Record SDK ABI and supported game version.

Deliverables:

- Minimal ActionMod plugin.
- Development environment documentation.
- Plugin lifecycle test report.

Acceptance criteria:

- Plugin loads successfully.
- Plugin can be enabled and disabled.
- No persistent modification remains after disabling.
- Invalid plugin configuration fails safely.

## Phase 1 — Runtime Skeleton Discovery

Priority: Critical.

Do not modify character bones yet.

Tasks:

1. Identify the current controllable character.
2. Discover its Animator and skeleton hierarchy.
3. Resolve Humanoid bone mappings.
4. Implement explicit-name fallback mapping.
5. Locate right shoulder, upper arm, lower arm and hand.
6. Record object identity and skeleton generation.
7. Detect character switching and destruction.

Build a read-only diagnostic interface.

Record:

- Character identity.
- Bone names.
- Local positions.
- Local rotations.
- World positions.
- Animator state.
- Relevant update callbacks.

Deliverables:

- Skeleton discovery module.
- Bone mapping report.
- Runtime diagnostic logs.

Acceptance criteria:

- Correctly identifies the current character.
- Correctly identifies the right arm chain.
- Detects character switching.
- Does not retain invalid object references.

## Phase 2 — Runtime Pose Overlay (RPO)

Priority: Critical.

This is the first major technical milestone.

Objective:

Apply a controllable Two-Bone IK overlay to the right arm while preserving original animations.

Tasks:

1. Identify the correct animation write stage.
2. Determine the execution order of Animator, BipedIK, SMC and MorphJob.
3. Identify the last suitable writable stage before rendering.
4. Implement a two-bone IK solver.
5. Implement local quaternion blending.
6. Add keyboard-controlled target positioning.
7. Implement smooth weight transitions.
8. Implement baseline restoration.
9. Handle target loss and character switching.

Important:

The IK solver must use the current frame's original animation pose as its baseline.

Do not accumulate previous-frame modifications.

If the animation system does not overwrite the affected bones every frame, explicitly restore the previous overlay before evaluating the next baseline.

Use ApplepieManager's Animation write lease and restoration contracts.

Do not assume that plugin write coordination automatically prevents native game animation systems from overwriting the result.

Deliverables:

- Right-arm IK controller.
- Pose overlay module.
- Runtime timing report.
- Lifecycle restoration tests.

Acceptance criteria:

- Original animation continues running.
- Right hand follows the keyboard-controlled target.
- Elbow direction remains stable.
- IK weight can transition between 0 and 1.
- Weight returning to zero restores the current animation pose.
- No residual offset after disabling or switching characters.

## Phase 3 — Interaction Engine

Priority: High.

Build a reusable interaction state machine.

Initial interaction primitives:

- Idle
- Observe
- Wave
- Point
- HighFive
- Handshake
- Withdraw
- Refuse

Each interaction should support:

- Enter
- Execute
- Maintain
- Interrupt
- Exit
- Cooldown

Implement interaction priority and conflict resolution.

Example:

A running HighFive interaction must be interruptible if the player withdraws their hand.

The character must release IK targets and restore its animation weight.

Deliverables:

- Interaction Engine.
- Action sequencing system.
- Interaction configuration format.

Acceptance criteria:

- Interactions can be interrupted.
- Multiple actions do not fight over the same bone chain.
- Invalid transitions are rejected.
- Character returns to its original animation behavior.

## Phase 4 — Character Pack

Priority: High.

Implement replaceable character configurations.

Initial structure:

CharacterPacks/
  ExampleCharacter/
    manifest.json
    skeleton.json
    personality.json
    interactions.json
    motions.json
    voices.json
    expressions.json

Requirements:

- Versioned schemas.
- Character identity validation.
- Bone mapping validation.
- Motion reference validation.
- Optional voice references.
- Per-interaction cooldowns.
- Behavior weights.
- Interruptibility settings.
- Hot reload.

Configuration replacement must be transactional.

If a new configuration is invalid, retain the last known working configuration.

Do not package proprietary game assets.

Use references to existing game resources where legally and technically supported.

Deliverables:

- Character Pack schema.
- Example Character Pack.
- Configuration loader.
- Validation system.

Acceptance criteria:

- Different configurations produce different interaction behavior.
- Invalid configurations do not destroy the active configuration.
- Silent configurations work.
- Partial overrides are supported.

## Phase 5 — Webcam Perception

Priority: Medium.

Implement an independent Python perception process.

Technology:

- Python
- OpenCV
- MediaPipe Hand Landmarker
- MediaPipe Pose Landmarker

Initial gestures:

- Open palm.
- Closed fist.
- Wave.
- Point.
- Hand approaching camera.
- Hand withdrawing.
- Palm orientation.

Implement coordinate normalization.

Do not assume MediaPipe world landmarks represent absolute camera-space coordinates.

Use image-space position for initial target mapping and world landmarks for local hand geometry.

IPC protocol should include:

- Protocol version.
- Session ID.
- Sequence number.
- Timestamp.
- Tracking state.
- Hand landmarks.
- Estimated target position.
- Gesture classification.

The game plugin should consume the newest valid sample.

Stale samples must be discarded.

Tracking loss must trigger the same safe fade-out mechanism as manual withdrawal.

Deliverables:

- Perception service.
- IPC protocol specification.
- Webcam calibration utility.
- Gesture recognition tests.

Acceptance criteria:

- Stable hand tracking.
- Correct gesture classification.
- No unbounded accumulation of old samples.
- Tracking loss safely terminates active interactions.

## Phase 6 — Voice and Expression Integration

Priority: Medium.

Do not implement TTS.

Use original character voice resources where supported.

Tasks:

- Build voice semantic indexes.
- Classify existing voice lines.
- Associate voice references with interaction states.
- Add playback cooldowns.
- Prevent inappropriate repeated playback.
- Add facial expression mappings.
- Synchronize expression transitions with actions.

If no appropriate voice exists, use silent reactions.

Never force a voice line simply because the interaction requires one.

Deliverables:

- Voice dispatcher.
- Voice metadata schema.
- Expression controller.

## Phase 7 — AI Intent Classification

Priority: Low, after deterministic interaction works.

AI should interpret ambiguous player behavior and select among available interactions.

AI must not directly write bone transforms.

Expected output:

- Intent.
- Target.
- Confidence.
- Suggested interaction.
- Context metadata.

The Interaction Engine remains responsible for validation and execution.

Provide replaceable AI providers:

- Rule-based.
- Local lightweight model.
- Local multimodal model.
- Remote API.

No generated character dialogue or TTS in the initial design.

Character personality constraints must be enforced independently of the AI provider.

---

# 4. Development Priorities

Strict priority order:

1. Plugin lifecycle.
2. Skeleton discovery.
3. Animation pipeline timing.
4. Right-arm IK overlay.
5. Pose restoration.
6. Interaction Engine.
7. Character Pack.
8. Webcam perception.
9. Original voice integration.
10. AI intent classification.

Do not start later phases until the previous phase has passed its acceptance criteria.

# 5. Engineering Constraints

- Do not modify or bypass anti-cheat.
- Do not assume BepInEx or Harmony compatibility.
- Do not replace the original Animator.
- Do not globally disable native animation systems to simplify IK.
- Do not retain invalid Unity object references.
- Do not perform Unity object manipulation from arbitrary worker threads.
- Do not distribute proprietary game assets.
- Do not execute arbitrary scripts from Character Packs.
- Do not let AI directly manipulate native game memory.
- Preserve restoration information until restoration is confirmed.

# 6. Testing Strategy

Separate tests into three categories.

Unit Tests:

- IK mathematics.
- Quaternion blending.
- State transitions.
- Configuration validation.
- IPC packet validation.

Integration Tests:

- Applepie plugin lifecycle.
- Character discovery.
- Animation stage integration.
- IK overlay.
- Character switching.
- Restoration.

Runtime Tests:

- Original animation continuity.
- Stable hand tracking.
- Interrupted interactions.
- Tracking loss.
- Plugin disable.
- Game shutdown.

Avoid copying game source or creating enormous mock implementations.

Prioritize small, meaningful tests and actual runtime verification.

# 7. Immediate Next Tasks

1. Repeat the passive baseline on another operator. Start a new proof sequence for each binding. On the first operator, anatomical clips, streamed samples, input loss and attachment changes have been observed.
2. Recheck both live skin palettes on the new rig. Before live testing, `python tests/rig_clips.py actions/high-wave.json` runs a shoulder action on four operators' recorded arm poses with a proxy torso.
3. Verify an overlapping Morph target before allowing a chain that intersects its write set. Keep ordinary F8 passive.
4. Use the verified trajectory limits when extending gesture triggers and sustained pose driving.
