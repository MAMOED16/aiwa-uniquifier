import Foundation
import AVFoundation
import CoreImage
import Metal
import VideoToolbox

struct Failure: Error, CustomStringConvertible { let description: String; init(_ s: String) { description = s } }
struct Config: Decodable {
    let source: String; let output: String; let image: String?
    let width: Int; let height: Int; let fps: Double; let main: Double; let duration: Double
    let speed: Double; let videoOffset: Double
    let contrast: Double; let saturation: Double; let gamma: Double; let brightness: Double
    let red: Double; let blue: Double; let black: [Int]
    let overlay: String?
    let opacity: Double
    let blend: String
    let blur: Double
    let quality: Double?
    let slateFrames: Int?
    let keySeconds: Double?
    let samples: [Double]?
    let sampleLength: Double?
    let preview: Bool?
    let diagnostics: Bool?
}
func execute(_ c: Config) throws {
    Thread.current.qualityOfService = .userInitiated
    let activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiated], reason: "Video export")
    defer { ProcessInfo.processInfo.endActivity(activity) }
    let began = ProcessInfo.processInfo.systemUptime
    var gpuKernelSeconds = 0.0, renderWallSeconds = 0.0, writerWaitSeconds = 0.0, appendSeconds = 0.0, decodeSeconds = 0.0
    var gpuPasses = 0, gpuTasks = 0
    var mainWallSeconds = 0.0
    guard let device = MTLCreateSystemDefaultDevice() else { throw Failure("Metal device unavailable") }
    let context = CIContext(mtlDevice: device, options: [.cacheIntermediates: false])
    // Build the same RGB transfer curve that AVFoundation derives from the
    // encoded track. CGColorSpace.itur_709 has a different tone response on Mac.
    let videoTags: [String:Any] = [
        kCVImageBufferColorPrimariesKey as String: kCVImageBufferColorPrimaries_ITU_R_709_2,
        kCVImageBufferTransferFunctionKey as String: kCVImageBufferTransferFunction_ITU_R_709_2,
        kCVImageBufferYCbCrMatrixKey as String: kCVImageBufferYCbCrMatrix_ITU_R_709_2]
    guard let cs = CVImageBufferCreateColorSpaceFromAttachments(videoTags as CFDictionary)?.takeRetainedValue()
        else { throw Failure("Cannot create BT.709 video color space") }
    let rect = CGRect(x: 0, y: 0, width: c.width, height: c.height)
    let asset = AVURLAsset(url: URL(fileURLWithPath: c.source))
    guard let track = asset.tracks(withMediaType: .video).first else { throw Failure("No video track") }
    // Seek to a few short windows without decoding all intervening frames.
    let reader: AVAssetReader
    let inputTrack: AVAssetTrack
    if let offsets = c.samples, let length = c.sampleLength {
        let composition = AVMutableComposition()
        guard let clips = composition.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)
            else { throw Failure("Cannot create quality sample") }
        for offset in offsets {
            let start = CMTimeAdd(track.timeRange.start, CMTime(seconds: offset, preferredTimescale: 600000))
            let range = CMTimeRange(start: start, duration: CMTime(seconds: length, preferredTimescale: 600000))
            try clips.insertTimeRange(range, of: track, at: composition.duration)
        }
        reader = try AVAssetReader(asset: composition)
        inputTrack = clips
    } else {
        reader = try AVAssetReader(asset: asset)
        inputTrack = track
    }
    let readOutput = AVAssetReaderTrackOutput(track: inputTrack, outputSettings: [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
        kCVPixelBufferMetalCompatibilityKey as String: true])
    readOutput.alwaysCopiesSampleData = false
    reader.add(readOutput)
    guard reader.startReading() else { throw reader.error ?? Failure("Reader failed") }
    defer { reader.cancelReading() }
    func resize(_ image: CIImage) -> CIImage {
        let shifted = image.transformed(by: CGAffineTransform(translationX: -image.extent.minX, y: -image.extent.minY))
        return shifted.transformed(by: CGAffineTransform(scaleX: rect.width/shifted.extent.width, y: rect.height/shifted.extent.height)).cropped(to: rect)
    }
    func grade(_ buffer: CVPixelBuffer) -> CIImage {
        var image = resize(CIImage(cvPixelBuffer: buffer).transformed(by: track.preferredTransform))
        image = image.applyingFilter("CIColorControls", parameters: [kCIInputContrastKey:c.contrast, kCIInputSaturationKey:c.saturation, kCIInputBrightnessKey:c.brightness])
        image = image.applyingFilter("CIGammaAdjust", parameters: ["inputPower":1/c.gamma])
        image = image.applyingFilter("CIColorMatrix", parameters: ["inputRVector":CIVector(x:c.red,y:0,z:0,w:0), "inputBVector":CIVector(x:0,y:0,z:c.blue,w:0)])
        return image
    }
    var art: CIImage?
    if let path = c.overlay, !path.isEmpty, c.opacity > 0 {
        guard let layer = CIImage(contentsOf:URL(fileURLWithPath:path)) else { throw Failure("Cannot read overlay") }
        art = resize(layer)
    }
    func styled(_ base: CIImage) -> CIImage {
        guard let layer = art else { return base }
        let filters = ["screen":"CIScreenBlendMode", "add":"CIAdditionCompositing", "multiply":"CIMultiplyBlendMode",
                       "overlay":"CIOverlayBlendMode", "luminosity":"CILuminosityBlendMode"]
        let mixed = layer.applyingFilter(filters[c.blend] ?? "CISourceOverCompositing", parameters:[kCIInputBackgroundImageKey:base])
        return base.applyingFilter("CIDissolveTransition", parameters:[kCIInputTargetImageKey:mixed,kCIInputTimeKey:c.opacity]).cropped(to:rect)
    }
    if c.preview == true {
        guard let sample = readOutput.copyNextSampleBuffer(), let frame = CMSampleBufferGetImageBuffer(sample) else { throw Failure("Empty video") }
        try context.writePNGRepresentation(of: styled(grade(frame)), to: URL(fileURLWithPath:c.output), format:.RGBA8, colorSpace:CGColorSpace(name: CGColorSpace.sRGB)!)
        return
    }
    let writer = try AVAssetWriter(outputURL: URL(fileURLWithPath: c.output), fileType: .mp4)
    guard let quality = c.quality, (0...1).contains(quality) else { throw Failure("Missing Apple Q") }
    let compression: [String:Any] = [
        kVTCompressionPropertyKey_Quality as String: quality,
        AVVideoAllowFrameReorderingKey: true,
        AVVideoProfileLevelKey: kVTProfileLevel_HEVC_Main_AutoLevel,
        AVVideoExpectedSourceFrameRateKey: c.fps,
        AVVideoMaxKeyFrameIntervalKey: Int(c.fps*2),
        AVVideoMaxKeyFrameIntervalDurationKey: c.keySeconds ?? 4.0]
    let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
        AVVideoCodecKey: AVVideoCodecType.hevc,
        AVVideoWidthKey: c.width, AVVideoHeightKey: c.height,
        AVVideoEncoderSpecificationKey: [kVTVideoEncoderSpecification_RequireHardwareAcceleratedVideoEncoder as String: true],
        AVVideoColorPropertiesKey: [AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
            AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2, AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2],
        AVVideoCompressionPropertiesKey: compression])
    input.expectsMediaDataInRealTime = false
    input.mediaTimeScale = 600000
    let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
        kCVPixelBufferWidthKey as String: c.width, kCVPixelBufferHeightKey as String: c.height,
        kCVPixelBufferMetalCompatibilityKey as String: true,
        kCVPixelBufferIOSurfacePropertiesKey as String: [:]])
    writer.add(input)
    guard writer.startWriting() else { throw writer.error ?? Failure("Writer failed") }
    writer.startSession(atSourceTime: .zero)
    guard let pool = adaptor.pixelBufferPool else { throw Failure("No pixel buffer pool") }
    func render(_ image: CIImage) throws -> CVPixelBuffer {
        var pixel: CVPixelBuffer?
        guard CVPixelBufferPoolCreatePixelBuffer(nil, pool, &pixel) == kCVReturnSuccess, let buffer = pixel else {
            throw Failure("Cannot allocate Metal pixel buffer")
        }
        CVBufferSetAttachments(buffer, videoTags as CFDictionary, .shouldPropagate)
        let renderStart = ProcessInfo.processInfo.systemUptime
        if c.diagnostics == true {
            let destination = CIRenderDestination(pixelBuffer: buffer)
            destination.colorSpace = cs
            let task = try context.startTask(toRender: image, from: rect, to: destination, at: .zero)
            let info = try task.waitUntilCompleted()
            gpuKernelSeconds += info.kernelExecutionTime
            gpuPasses += info.passCount
            gpuTasks += 1
        } else {
            context.render(image, to: buffer, bounds: rect, colorSpace: cs)
        }
        renderWallSeconds += ProcessInfo.processInfo.systemUptime-renderStart
        return buffer
    }
    let black = try render(CIImage(color: .black).cropped(to: rect))
    let tailImage: CIImage
    if let path = c.image, !path.isEmpty {
        guard let image = CIImage(contentsOf: URL(fileURLWithPath: path)) else { throw Failure("Cannot read tail image") }
        tailImage = resize(image)
    } else {
        tailImage = CIImage(color: CIColor(red: 24/255, green: 35/255, blue: 53/255)).cropped(to: rect)
    }
    let tail = try render(styled(tailImage))
    let blackFrames = Set(c.black)
    var current = readOutput.copyNextSampleBuffer()
    guard let first = current else { throw Failure("Empty video") }
    let origin = CMSampleBufferGetPresentationTimeStamp(first).seconds
    var next = readOutput.copyNextSampleBuffer()
    var cached: CVPixelBuffer? = nil
    let mainCount = Int((c.main*c.fps).rounded())
    let count = c.slateFrames.map { mainCount + $0 } ?? Int((c.duration*c.fps).rounded())
    var rendered = 0
    for n in 0..<count {
        try autoreleasepool {
            let t = n >= mainCount && c.slateFrames != nil
                ? c.main + Double(n-mainCount)/2 : Double(n)/c.fps
            let waitStart = ProcessInfo.processInfo.systemUptime
            while !input.isReadyForMoreMediaData {
                if writer.status == .failed { throw writer.error ?? Failure("Writer stalled") }
                Thread.sleep(forTimeInterval: 0.001)
            }
            writerWaitSeconds += ProcessInfo.processInfo.systemUptime-waitStart
            if n == mainCount { mainWallSeconds = ProcessInfo.processInfo.systemUptime-began }
            let pixel: CVPixelBuffer
            if n >= mainCount {
                pixel = blackFrames.contains(n) ? black : tail
            } else {
                let sourceTime = max(0, t*c.speed-c.videoOffset)
                while let candidate = next, CMSampleBufferGetPresentationTimeStamp(candidate).seconds-origin <= sourceTime+0.000001 {
                    current = candidate
                    let decodeStart = ProcessInfo.processInfo.systemUptime
                    next = readOutput.copyNextSampleBuffer()
                    decodeSeconds += ProcessInfo.processInfo.systemUptime-decodeStart
                    cached = nil
                }
                if blackFrames.contains(n) { pixel = black }
                else {
                    if t < c.blur || (n > 0 && Double(n-1)/c.fps < c.blur) { cached = nil }
                    if cached == nil {
                        guard let sample = current, let buffer = CMSampleBufferGetImageBuffer(sample) else { throw Failure("Missing decoded frame") }
                        var image = styled(grade(buffer))
                        if c.blur > t {
                            image = image.clampedToExtent().applyingGaussianBlur(sigma: min(rect.width,rect.height)/22.5*(1-t/c.blur)).cropped(to: rect)
                        }
                        cached = try render(image); rendered += 1
                    }
                    pixel = cached!
                }
            }
            let pts = CMTime(seconds: t, preferredTimescale: 600000)
            let appendStart = ProcessInfo.processInfo.systemUptime
            guard adaptor.append(pixel, withPresentationTime: pts) else { throw writer.error ?? Failure("Append failed") }
            appendSeconds += ProcessInfo.processInfo.systemUptime-appendStart
            if n % 120 == 0 { print("out_time_us=\(Int(t*1e6))"); fflush(stdout) }
        }
    }
    if mainWallSeconds == 0 { mainWallSeconds = ProcessInfo.processInfo.systemUptime-began }
    if reader.status == .failed { throw reader.error ?? Failure("Decode failed") }
    writer.endSession(atSourceTime: CMTime(seconds:c.duration,preferredTimescale:600000))
    input.markAsFinished()
    let done = DispatchSemaphore(value:0)
    let finishStart = ProcessInfo.processInfo.systemUptime
    writer.finishWriting { done.signal() }
    done.wait()
    guard writer.status == .completed else { throw writer.error ?? Failure("Incomplete output") }
    let metrics: [String: Any] = ["device":device.name, "hardware_encoder_required":true,
        "wall_seconds":ProcessInfo.processInfo.systemUptime-began, "main_wall_seconds":mainWallSeconds,
        "gpu_kernel_seconds":c.diagnostics == true ? gpuKernelSeconds as Any : NSNull(), "gpu_tasks":gpuTasks, "gpu_passes":gpuPasses,
        "render_wall_seconds":renderWallSeconds, "reader_wait_seconds":decodeSeconds,
        "encoder_backpressure_seconds":writerWaitSeconds, "append_seconds":appendSeconds,
        "finish_seconds":ProcessInfo.processInfo.systemUptime-finishStart,
        "source_frames_rendered":rendered, "output_frames":count, "diagnostics":c.diagnostics == true]
    let metricsData = try JSONSerialization.data(withJSONObject:metrics,options:[.sortedKeys])
    fputs("NATIVE_METRICS="+String(data:metricsData,encoding:.utf8)!+"\n",stderr)
    fputs("Metal GPU: \(device.name); hardware HEVC required; rendered source frames: \(rendered); output frames: \(count)\n", stderr)
}
do {
    let data = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
    try execute(JSONDecoder().decode(Config.self,from:data))
} catch { fputs("\(error)\n",stderr); exit(1) }
