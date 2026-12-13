# listenws

The adapter maps WebSocket data and closes to the listen family's socket
port. The relay owns writes, and dropping the transport interrupts a blocked
reader. An empty close stays empty (`TestPeerReportsEmptyClose`).
