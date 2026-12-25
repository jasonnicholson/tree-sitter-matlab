function serve_trees(job)
% Parses one small job after the other, so that MATLAB has to start only once.
%
% job/<n>/ready says that job n can start, job/stop that there are no more. Without a
% new job for ten minutes it ends by itself.

number = 1;
waiting = tic;
while toc(waiting) < 600
    if isfile(fullfile(job, 'stop'))
        break
    end
    folder = fullfile(job, sprintf('%d', number));
    if isfile(fullfile(folder, 'ready'))
        count = str2double(fileread(fullfile(folder, 'ready')));
        dump_trees(folder, 1, count);
        number = number + 1;
        waiting = tic;
    else
        pause(0.02);
    end
end
fclose(fopen(fullfile(job, 'stopped'), 'w'));
end
