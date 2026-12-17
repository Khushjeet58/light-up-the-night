FROM public.ecr.aws/lambda/python:3.13
RUN pip install --no-cache-dir ortools
COPY handler.py solver.py state.json ${LAMBDA_TASK_ROOT}/
CMD ["handler.handler"]
