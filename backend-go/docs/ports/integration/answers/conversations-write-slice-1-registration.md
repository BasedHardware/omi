# Conversations write Slice 1 registration

Round 6 registers `conversations-write` in parityd and generates the apid
factory entry. Parityd supplies fixture recovery and Dream adapters. The apid
factory supplies no recovery adapter, so it contributes zero routes.
Title and starred still require the committed-row renderer.
