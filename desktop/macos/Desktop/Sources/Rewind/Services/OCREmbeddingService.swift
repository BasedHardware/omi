import Accelerate
import Foundation

/// Cloud semantic search over the screenshot vectors a Mac already stores (no in-memory index).
///
/// Omi no longer sends screen text out to be embedded, so no new vectors are added here. Only the
/// person's own search query is embedded, and it is compared with stored vectors on this Mac. This
/// is the fallback for paid accounts whose Mac has no on-device embedding engine; everyone else
/// searches through `LocalEmbeddingIndexer` and keyword search.
actor OCREmbeddingService {
  static let shared = OCREmbeddingService()

  private let embeddingDimension = EmbeddingService.embeddingDimension
  private let ownerAuthority: EmbeddingOwnerAuthority = .runtime
  private let screenPolicy: @Sendable () -> ScreenEmbeddingPolicy = { ScreenEmbeddingPolicy.cached() }

  // MARK: - Text Formatting

  /// Format screenshot text for on-device embedding: prepend app context for better retrieval
  static func formatForEmbedding(ocrText: String, appName: String, windowTitle: String?) -> String {
    var result = "[\(appName)]"
    if let title = windowTitle, !title.isEmpty {
      result += " \(title)"
    }
    result += "\n\(ocrText)"
    return result
  }

  // MARK: - Disk-Based Semantic Search

  /// Search for screenshots similar to a query using disk-based vector search.
  /// Reads screenshot embedding BLOBs in batches, computes cosine similarity via vDSP.
  /// How many stored embeddings one semantic search will compare against.
  ///
  /// The comparison is a linear scan — every blob is read and dotted with the query — so the cost
  /// of an unbounded range is the size of the capture history, which is now allowed to be
  /// unlimited. At 768 dimensions a blob is ~3 KB, so this budget is roughly 60 MB read and 20,000
  /// dot products: milliseconds of work and bounded memory, regardless of how many months the user
  /// has kept. `readEmbeddingBatch` returns newest-first, so spending the budget means comparing
  /// against the most recent frames rather than an arbitrary slice.
  static let defaultEmbeddingScanBudget = 20_000

  func searchSimilar(
    query: String,
    startDate: Date? = nil,
    endDate: Date? = nil,
    appFilter: String? = nil,
    topK: Int = 50,
    maxScannedEmbeddings: Int = defaultEmbeddingScanBudget
  ) async throws -> [(screenshotId: Int64, similarity: Float)] {
    guard let ownerSnapshot = RewindCaptureOwnerSnapshot.capture(),
      ownerSnapshot.isCurrent(),
      let cloudAuthorization = ownerAuthority.capture(),
      cloudAuthorization.ownerID == ownerSnapshot.ownerID, ownerAuthority.isCurrent(cloudAuthorization)
    else { throw LocalMutationAuthorizationError.revoked }
    guard screenPolicy().allowsCloudEmbeddings else { return [] }
    // Embed the query with RETRIEVAL_QUERY task type for asymmetric search
    let queryEmbedding = try await EmbeddingService.shared.embed(
      text: query, taskType: "RETRIEVAL_QUERY", authorization: cloudAuthorization)
    guard ownerSnapshot.isCurrent(), ownerAuthority.isCurrent(cloudAuthorization) else {
      throw LocalMutationAuthorizationError.revoked
    }

    let batchSize = 5000
    var offset = 0
    var scanned = 0
    var topResults: [(screenshotId: Int64, similarity: Float)] = []

    while scanned < maxScannedEmbeddings {
      let batch = try await RewindDatabase.shared.readEmbeddingBatch(
        startDate: startDate,
        endDate: endDate,
        appFilter: appFilter,
        limit: min(batchSize, maxScannedEmbeddings - scanned),
        offset: offset
      )
      guard ownerSnapshot.isCurrent(), ownerAuthority.isCurrent(cloudAuthorization) else {
        throw LocalMutationAuthorizationError.revoked
      }

      if batch.isEmpty { break }
      scanned += batch.count

      for (screenshotId, embeddingData) in batch {
        guard let storedEmbedding = dataToFloats(embeddingData) else { continue }
        let sim = cosineSimilarity(queryEmbedding, storedEmbedding)
        topResults.append((screenshotId: screenshotId, similarity: sim))
      }

      // Compact top results periodically to keep memory bounded
      if topResults.count > topK * 2 {
        topResults.sort { $0.similarity > $1.similarity }
        topResults = Array(topResults.prefix(topK))
      }

      offset += batch.count
    }

    // Final sort and trim
    guard ownerSnapshot.isCurrent(), ownerAuthority.isCurrent(cloudAuthorization) else {
      throw LocalMutationAuthorizationError.revoked
    }
    topResults.sort { $0.similarity > $1.similarity }
    return Array(topResults.prefix(topK))
  }

  // MARK: - Helpers

  /// Cosine similarity using Accelerate vDSP
  private func cosineSimilarity(_ a: [Float], _ b: [Float]) -> Float {
    guard a.count == b.count, !a.isEmpty else { return 0 }
    var dot: Float = 0
    vDSP_dotpr(a, 1, b, 1, &dot, vDSP_Length(a.count))
    // Vectors are pre-normalized, so dot product = cosine similarity
    return dot
  }

  /// Convert Data (BLOB) back to [Float]
  private func dataToFloats(_ data: Data) -> [Float]? {
    guard data.count == embeddingDimension * MemoryLayout<Float>.size else { return nil }
    return data.withUnsafeBytes { raw in
      Array(raw.bindMemory(to: Float.self))
    }
  }
}
