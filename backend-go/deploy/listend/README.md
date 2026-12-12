# listend

The chart renders zero replicas and a standalone NEG with no endpoints by
default. The load balancer configuration lives outside this chart. Configure
the image, upstream and Firebase project before bringing up a passthrough
cohort. LEP1 activation also needs the Python receiver and its trusted pod CIDRs.

From the repository root:

```sh
docker build -f backend-go/Dockerfile.listend -t listend:local .
helm template listend backend-go/deploy/listend
```
