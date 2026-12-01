//
//  UpdateManager.swift
//  mcumgr_flutter
//
//  Created by Mykola Kibysh on 11/12/2020.
//

import Foundation
import iOSMcuManagerLibrary
import CoreBluetooth

protocol UpdateManagerDelegate: AnyObject {
    func updateCompleted(manager: UpdateManager)
}

class UpdateManager {
    /// The manager key ("<peripheral identifier>#<attempt>"): every event carries it.
    let key: String
    /// Set by close(): a closed attempt reports nothing more.
    private(set) var closed = false
    let transport: McuMgrBleTransport
    let progressStreamHandler: StreamHandler
    let stateStreamHandler: StreamHandler
    let logStreamHandler: StreamHandler
    let peripheral: CBPeripheral
    let updateLogger: UpdateLogger
    
    let imageManager: ImageManager
    
    private (set) lazy var dfuManager: FirmwareUpgradeManager = FirmwareUpgradeManager(transporter: self.transport, delegate: self)
    
    init(key: String, peripheral: CBPeripheral, progressStreamHandler: StreamHandler, stateStreamHandler: StreamHandler, logStreamHandler: StreamHandler, updateLogger: UpdateLogger) {
        self.key = key
        self.peripheral = peripheral
        self.transport = McuMgrBleTransport(peripheral)
        self.progressStreamHandler = progressStreamHandler
        self.stateStreamHandler = stateStreamHandler
        self.updateLogger = updateLogger
        self.logStreamHandler = logStreamHandler
        self.imageManager = ImageManager(transporter: self.transport)
    }
    
    func update(hash: Data, data: Data, config: FirmwareUpgradeConfiguration) throws {
        dfuManager.logDelegate = updateLogger
        try dfuManager.start(hash: hash, data: data, using: config)
    }
    
    func update(images: [ImageManager.Image], config: FirmwareUpgradeConfiguration) throws {
        dfuManager.logDelegate = updateLogger
        try dfuManager.start(images: images, using: config)
    }
    
    func pause() {
        if dfuManager.isInProgress() {
            dfuManager.pause()
        }
    }
    
    func resume() {
        if dfuManager.isPaused() {
            dfuManager.resume()
        }
    }

    func cancel() {
        dfuManager.cancel()
    }

    func close() {
        guard !closed else { return }
        closed = true
        if dfuManager.isInProgress() || dfuManager.isPaused() {
            dfuManager.cancel()
        }
        transport.close()
    }
}

extension UpdateManager: FirmwareUpgradeDelegate {
    func upgradeDidStart(controller: FirmwareUpgradeController) {
        
    }
    
    func upgradeStateDidChange(from previousState: FirmwareUpgradeState, to newState: FirmwareUpgradeState) {
        guard !closed else { return }
        do {
            let oldProtoState = previousState.toProto()
            let newProtoState = newState.toProto()
            var changes = ProtoUpdateStateChanges()
            changes.oldState = oldProtoState
            changes.newState = newProtoState
            
            let arg = ProtoUpdateStateChangesStreamArg(updateStateChanges: changes, key: key)
            let data = try arg.serializedData()
            stateStreamHandler.sink?(FlutterStandardTypedData(bytes: data))
        } catch let e {
            let error = FlutterError(error: e, code: ErrorCode.flutterTypeError)
            stateStreamHandler.sink?(error)
        }
    }
    
    func upgradeDidComplete() {
        guard !closed else { return }
        var stateChangesArg = ProtoUpdateStateChangesStreamArg(updateStateChanges: nil, key: key)
        stateChangesArg.done = true
        
        var progressArg = ProtoProgressUpdateStreamArg(progressUpdate: nil, key: key)
        progressArg.done = true
        
        var logArg = ProtoLogMessageStreamArg()
        logArg.uuid = key
        logArg.done = true
        
        do {
            let statusData = try stateChangesArg.serializedData()
            stateStreamHandler.sink?(FlutterStandardTypedData(bytes: statusData))
            
            let progressData = try progressArg.serializedData()
            progressStreamHandler.sink?(FlutterStandardTypedData(bytes: progressData))
            
            let logData = try logArg.serializedData()
            logStreamHandler.sink?(FlutterStandardTypedData(bytes: logData))
        } catch let e {
            let error = FlutterError(error: e, code: ErrorCode.flutterTypeError)
            stateStreamHandler.sink?(error)
        }
    }
    
    func upgradeDidFail(inState state: FirmwareUpgradeState, with error: Error) {
        guard !closed else { return }
        var changes = ProtoUpdateStateChanges()
        changes.oldState = state.toProto()
        changes.newState = state.toProto()
        
        var arg = ProtoUpdateStateChangesStreamArg(updateStateChanges: changes, key: key)
        arg.error = ProtoError(localizedDescription: error.localizedDescription)
        
        var progressArg = ProtoProgressUpdateStreamArg(progressUpdate: nil, key: key)
        progressArg.done = true
        
        var logArg = ProtoLogMessageStreamArg()
        logArg.uuid = key
        logArg.done = true
        
        do {
            let data = try arg.serializedData()
            stateStreamHandler.sink?(FlutterStandardTypedData(bytes: data))
            
            let progressData = try progressArg.serializedData()
            progressStreamHandler.sink?(FlutterStandardTypedData(bytes: progressData))
            
            let logData = try logArg.serializedData()
            logStreamHandler.sink?(FlutterStandardTypedData(bytes: logData))
        } catch let e {
            let error = FlutterError(error: e, code: ErrorCode.flutterTypeError)
            stateStreamHandler.sink?(error)
        }
    }
    
    func upgradeDidCancel(state: FirmwareUpgradeState) {
        guard !closed else { return }
        do {
            var changes = ProtoUpdateStateChanges()
            changes.canceled = true
            changes.oldState = state.toProto()
            changes.newState = state.toProto()
            
            let arg = ProtoUpdateStateChangesStreamArg(updateStateChanges: changes, key: key)
            stateStreamHandler.sink?(FlutterStandardTypedData(bytes: try arg.serializedData()))
        } catch let e {
            let error = FlutterError(error: e, code: ErrorCode.flutterTypeError)
            stateStreamHandler.sink?(error)
        }
    }
    
    func uploadProgressDidChange(bytesSent: Int, imageSize: Int, timestamp: Date) {
        guard !closed else { return }
        do {
            var progressUpdate = ProtoProgressUpdate()
            progressUpdate.bytesSent = UInt64(Int64(bytesSent))
            progressUpdate.imageSize = UInt64(Int64(imageSize))
            progressUpdate.timestamp = timestamp.timeIntervalSince1970
            
            let arg = ProtoProgressUpdateStreamArg(progressUpdate: progressUpdate, key: key)
            let data = try arg.serializedData()
            let flutterData = FlutterStandardTypedData(bytes: data)
            progressStreamHandler.sink?(flutterData)
        } catch let e {
            let error = FlutterError(error: e, code: ErrorCode.flutterTypeError)
            progressStreamHandler.sink?(error)
        }
    }
}
