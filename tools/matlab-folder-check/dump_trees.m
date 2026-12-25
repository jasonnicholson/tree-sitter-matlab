function dump_trees(job, first, last)
% Parses files first..last of a job with MATLAB's own parsers. No file is run.
%
% job/files.bin holds the bytes of all files, job/index.txt the offset and the length of
% each, job/names.txt its name without the folder.
% job/part<first> gets, for each file, the number of nodes and the node table of mtree.
% job/part<first>.txt gets whether pcode, which uses the parser that runs code, accepts it.

warning('off', 'all');
messages = strcmp(getenv('FOLDER_CHECK_MESSAGES'), '1');
index = readmatrix(fullfile(job, 'index.txt'), 'FileType', 'text', 'Delimiter', '\t', ...
    'OutputType', 'double', 'Range', [1 1]);
names = readlines(fullfile(job, 'names.txt'), 'Encoding', 'UTF-8');
source = fopen(fullfile(job, 'files.bin'));
out = fullfile(job, sprintf('part%d', first));
table = fopen(out, 'w');
notes = fopen([out '.txt'], 'w', 'n', 'UTF-8');
% columns: kind, left, right, next, position, size, true parent, first and last character
columns = [1 2 3 4 5 6 13 11 12];
kinds = struct(mtree('x')).KK;
fprintf(notes, 'kinds\t%s\n', strjoin(kinds, ' '));
for i = first:last
    fseek(source, index(i, 1), 'bof');
    bytes = fread(source, [1 index(i, 2)], '*uint8');
    % One character for each byte, so that positions are byte offsets. MATLAB takes a
    % UTF-8 byte order mark away when it reads a file, so here it becomes blanks.
    text = char(bytes);
    if startsWith(text, char([239 187 191]))
        text(1:3) = ' ';
    end
    try
        tree = struct(mtree(text, '-comments'));
        nodes = tree.T(:, columns);
        wrong = '';
    catch failure
        nodes = zeros(0, numel(columns));
        wrong = failure.identifier;
    end
    fwrite(table, [i size(nodes, 1)], 'int32');
    fwrite(table, nodes', 'int32');
    % pcode needs a file with the right name. The copy is never on the path of MATLAB.
    folder = fullfile(job, sprintf('copy%d', i));
    mkdir(folder);
    copy = fullfile(folder, char(names(i)));
    file = fopen(copy, 'w');
    message = '';
    if file < 0
        verdict = 'not checked';
    else
        fwrite(file, bytes);
        fclose(file);
        try
            % In place: in the current folder, a dir.p would hide the dir of MATLAB and run.
            pcode(copy, '-inplace');
            verdict = 'ok';
        catch failure
            % The message can quote the source, so only its identifier and line are kept.
            % The path comes first, and its name can also look like `Line2`.
            message = regexprep(failure.message, '^(Error: )?File: .*? (?=Line: )', '');
            verdict = strtrim([failure.identifier ' ' ...
                char(regexp(message, '(?<=[Ll]ine:? ?)\d+', 'match', 'once'))]);
            % Only --show has it, which only writes to the screen.
            message = regexprep(message, '\s+', ' ');
        end
    end
    rmdir(folder, 's');
    if ~messages
        message = '';
    end
    fprintf(notes, '%d\t%s\t%s\t%s\n', i, wrong, verdict, message);
end
fclose('all');
% Says that this part is complete.
fclose(fopen([out '.done'], 'w'));
end
