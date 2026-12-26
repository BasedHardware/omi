// Silero VAD speech-probability model on ONNX Runtime, used by push-to-talk.
// Push-to-talk's realtime hub uses it to tell speech from silence on the microphone.
import Foundation

#if canImport(OnnxRuntimeBindings)
  import OnnxRuntimeBindings
#elseif canImport(onnxruntime)
  import onnxruntime
#endif

// MARK: - Silero VAD Model (ONNX Runtime)

/// Wraps Silero VAD ONNX model for speech probability inference.
/// Input: 512 Float32 samples at 16kHz. Output: speech probability [0,1].
final class SileroVADModel {
  #if canImport(OnnxRuntimeBindings) || canImport(onnxruntime)
    private let session: ORTSession
    private let env: ORTEnv
    private var state: [Float]  // [2, 1, 128] = 256 floats (combined h+c for v5)

    private let stateSize = 2 * 1 * 128  // 256

    init?() {
      // SPM places processed resources in a module sub-bundle, not Bundle.main
      let resourceBundle =
        Bundle.main.url(forResource: "Omi Computer_Omi Computer", withExtension: "bundle")
        .flatMap { Bundle(url: $0) } ?? Bundle.main
      guard let modelPath = resourceBundle.path(forResource: "silero_vad", ofType: "onnx") else {
        log("SileroVADModel: silero_vad.onnx not found in bundle")
        return nil
      }

      do {
        env = try ORTEnv(loggingLevel: .warning)
        let sessionOptions = try ORTSessionOptions()
        try sessionOptions.setIntraOpNumThreads(1)
        session = try ORTSession(env: env, modelPath: modelPath, sessionOptions: sessionOptions)
        state = [Float](repeating: 0.0, count: stateSize)
      } catch {
        logError("SileroVADModel: Failed to create ONNX session", error: error)
        return nil
      }
    }

    /// Run inference on 512 Float32 samples. Returns speech probability.
    func predict(_ samples: [Float]) -> Float {
      assert(samples.count == 512, "Silero VAD expects exactly 512 samples")

      do {
        // Input tensor: [1, 512]
        let inputData = NSMutableData(bytes: samples, length: samples.count * MemoryLayout<Float>.size)
        let inputTensor = try ORTValue(
          tensorData: inputData,
          elementType: .float,
          shape: [1, 512] as [NSNumber]
        )

        // State tensor: [2, 1, 128] — combined hidden state for Silero v5
        let stateData = NSMutableData(bytes: state, length: state.count * MemoryLayout<Float>.size)
        let stateTensor = try ORTValue(
          tensorData: stateData,
          elementType: .float,
          shape: [2, 1, 128] as [NSNumber]
        )

        // Sample rate: scalar Int64
        var sr: Int64 = 16000
        let srData = NSMutableData(bytes: &sr, length: MemoryLayout<Int64>.size)
        let srTensor = try ORTValue(
          tensorData: srData,
          elementType: .int64,
          shape: [] as [NSNumber]
        )

        // Run inference
        let outputs = try session.run(
          withInputs: ["input": inputTensor, "state": stateTensor, "sr": srTensor],
          outputNames: Set(["output", "stateN"]),
          runOptions: nil
        )

        // Extract output probability from [1, 1] tensor
        guard let outputValue = outputs["output"] else { return 0.0 }
        let outputData = try outputValue.tensorData() as Data
        let probability = outputData.withUnsafeBytes { $0.load(as: Float.self) }

        // Update combined state from stateN output
        if let stateNValue = outputs["stateN"] {
          let stateNData = try stateNValue.tensorData() as Data
          stateNData.withUnsafeBytes { ptr in
            let floats = ptr.bindMemory(to: Float.self)
            if floats.count >= stateSize {
              for i in 0..<stateSize {
                state[i] = floats[i]
              }
            }
          }
        }

        return probability
      } catch {
        logError("SileroVADModel: Inference error", error: error)
        return 0.0
      }
    }

    func resetStates() {
      state = [Float](repeating: 0.0, count: stateSize)
    }
  #else
    init?() {
      log("SileroVADModel: onnxruntime not available — model disabled")
      return nil
    }

    func predict(_ samples: [Float]) -> Float { return 0.0 }
    func resetStates() {}
  #endif
}
