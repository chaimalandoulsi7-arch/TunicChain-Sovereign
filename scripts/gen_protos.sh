#!/usr/bin/env sh
# Regenerate gRPC stubs from the proto contract.
set -e
cd "$(dirname "$0")/.."
python -m grpc_tools.protoc -I protos --python_out=grpc_service/generated --pyi_out=grpc_service/generated \
  --grpc_python_out=grpc_service/generated protos/tunisovereign.proto
sed -i 's/^import tunisovereign_pb2 as/from . import tunisovereign_pb2 as/' grpc_service/generated/tunisovereign_pb2_grpc.py
echo "stubs regenerated in grpc_service/generated/"
