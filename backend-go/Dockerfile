FROM mirror.gcr.io/library/golang:1.27.5-bookworm@sha256:d545147393d9f53226bb60624f0f53a6173493c9d3eb456ec800e15b9152036e AS build
WORKDIR /src
ENV GOTOOLCHAIN=local
COPY go.mod go.sum ./
RUN go mod download
# Use the same pinned WAL decoder as listend.
RUN apt-get update && apt-get install --no-install-recommends -y pkg-config && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    curl -fLsS --retry 3 https://downloads.xiph.org/releases/opus/opus-1.6.1.tar.gz -o /tmp/opus.tgz; \
    echo "6ffcb593207be92584df15b32466ed64bbec99109f007c82205f0194572411a1  /tmp/opus.tgz" | sha256sum -c -; \
    tar -xzf /tmp/opus.tgz -C /tmp; cd /tmp/opus-1.6.1; \
    ./configure --prefix=/opus --disable-static --disable-extra-programs; \
    make -j4; make install

COPY cmd/workerd ./cmd/workerd
COPY internal ./internal
ARG TARGETOS TARGETARCH
RUN CGO_ENABLED=1 PKG_CONFIG_PATH=/opus/lib/pkgconfig go build -mod=readonly -trimpath -tags libopus -o /workerd ./cmd/workerd
RUN cp -L /opus/lib/libopus.so.0 /libopus.so.0
COPY cmd/batchshadowd ./cmd/batchshadowd
RUN CGO_ENABLED=0 GOOS="$TARGETOS" GOARCH="$TARGETARCH" \
    go build -mod=readonly -trimpath -o /batchshadowd ./cmd/batchshadowd
COPY cmd/pushd ./cmd/pushd
COPY cmd/internal ./cmd/internal
RUN CGO_ENABLED=0 GOOS="$TARGETOS" GOARCH="$TARGETARCH" \
    go build -mod=readonly -trimpath -o /pushd ./cmd/pushd
COPY cmd/maintd ./cmd/maintd
RUN CGO_ENABLED=0 GOOS="$TARGETOS" GOARCH="$TARGETARCH" \
    go build -mod=readonly -trimpath -o /maintd ./cmd/maintd

FROM mirror.gcr.io/library/debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
RUN apt-get update && apt-get upgrade -y && apt-get install --no-install-recommends -y ca-certificates ffmpeg && rm -rf /var/lib/apt/lists/*
COPY --from=build /libopus.so.0 /usr/local/lib/libopus.so.0
RUN ldconfig && ffmpeg -hide_banner -version
COPY --from=build /workerd /workerd
COPY --from=build /batchshadowd /batchshadowd
COPY --from=build /pushd /pushd
COPY --from=build /maintd /maintd
USER 65532:65532
EXPOSE 8080 9090
ENTRYPOINT ["/workerd"]
