#!/usr/bin/env sh
# One image, several roles: web | grpc | mcp | dashboard | simulator | test
set -e
cd /app

wait_for() { # host port name
  echo "waiting for $3 ($1:$2)..."
  for i in $(seq 1 90); do
    python -c "import socket,sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 2)" "$1" "$2" 2>/dev/null && return 0
    sleep 1
  done
  echo "$3 not reachable" && exit 1
}

case "$1" in
  web)
    wait_for postgres 5432 Postgres
    wait_for anvil 8545 Anvil
    python manage.py migrate --noinput
    python manage.py seed_demo
    [ -f ml/models/iforest_moisture.joblib ] || python manage.py train_detector
    python manage.py deploy_contract
    python manage.py collectstatic --noinput >/dev/null 2>&1 || true
    exec daphne -b 0.0.0.0 -p 8000 config.asgi:application
    ;;
  grpc)
    wait_for web 8000 "Django web"
    exec python manage.py run_grpc
    ;;
  mcp)
    wait_for web 8000 "Django web"
    exec python -m mcp_server.tuniwater_mcp --http 8765
    ;;
  dashboard)
    exec streamlit run dashboard/app.py --server.address 0.0.0.0 --server.port 8501 --server.headless true
    ;;
  simulator)
    wait_for grpc 50051 "gRPC server"
    shift
    exec python -m simulator.telemetry_simulator "$@"
    ;;
  test)
    wait_for postgres 5432 Postgres
    exec python -m pytest
    ;;
  *)
    exec "$@"
    ;;
esac
